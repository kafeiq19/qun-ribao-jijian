#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Pull a WeFlow / Alpha session into ChatLab jsonl for the daily-report pipeline."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

TZ = timezone(timedelta(hours=8))
DEFAULT_BASE = "http://127.0.0.1:5031"
PAGE = 5000
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class ApiError(Exception):
    def __init__(self, message: str, code: int = 1):
        super().__init__(message)
        self.code = code


def die(msg: str, code: int = 1) -> None:
    print(msg, file=sys.stderr)
    raise SystemExit(code)


def load_weflow_config() -> dict:
    raw = os.environ.get("WEFLOW_CONFIG")
    path = Path(raw) if raw else Path(os.environ.get("APPDATA", "")) / "weflow" / "WeFlow-config.json"
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def resolve_api(args) -> tuple[str, str]:
    cfg = load_weflow_config()
    host = args.host or cfg.get("httpApiHost") or "127.0.0.1"
    port = args.port or cfg.get("httpApiPort") or 5031
    base = (args.base or os.environ.get("WEFLOW_BASE") or f"http://{host}:{port}").rstrip("/")
    token = (
        args.token
        or os.environ.get("WEFLOW_TOKEN")
        or os.environ.get("ALPHA_HTTP_TOKEN")
        or cfg.get("httpApiToken")
        or ""
    )
    return base, token


def http_json(base: str, path: str, token: str, params: dict | None = None, timeout: int = 150) -> dict:
    q = urllib.parse.urlencode({k: v for k, v in (params or {}).items() if v not in (None, "")})
    url = f"{base}{path}"
    if q:
        url = f"{url}?{q}"
    headers = {"User-Agent": "qun-ribao-jijian/1.1"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with OPENER.open(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")[:400]
        if e.code in (401, 403):
            raise ApiError(
                "HTTP API 鉴权失败。Alpha 的令牌是加密保存的，脚本读不到。"
                "在设置里复制访问令牌，设到环境变量 WEFLOW_TOKEN 或 ALPHA_HTTP_TOKEN 后再跑。"
                "不要把令牌写进仓库。"
            )
        raise ApiError(f"HTTP {e.code} {path}: {body}")
    except urllib.error.URLError:
        raise ApiError(
            "连不上本机 HTTP API（默认 http://127.0.0.1:5031）。"
            "请打开 WeFlow 或 Alpha，在设置 → 接口与集成 → 本机 HTTP API 点「保存并启动」"
            "（旧版 WeFlow：设置 → API 服务）。桌面窗口要保持开着。"
        )


def parse_when(text: str | None, end_of_day: bool) -> int | None:
    if not text:
        return None
    text = text.strip()
    if re.fullmatch(r"\d{10}", text):
        return int(text)
    if re.fullmatch(r"\d{13}", text):
        return int(text) // 1000
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y%m%d"):
        try:
            dt = datetime.strptime(text, fmt)
            break
        except ValueError:
            dt = None
    if dt is None:
        die(f"无法解析时间: {text}（用 YYYY-MM-DD 或 YYYY-MM-DD HH:MM）")
    if fmt in ("%Y-%m-%d", "%Y%m%d") and end_of_day:
        dt = dt.replace(hour=23, minute=59, second=59)
    return int(dt.replace(tzinfo=TZ).timestamp())


def safe_name(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|]', "_", name).strip() or "group"
    return name[:40]


def short_id(talker: str) -> str:
    return hashlib.md5(talker.encode("utf-8")).hexdigest()[:10]


def list_sessions(base: str, token: str, keyword: str) -> list[dict]:
    out = []
    cursor = None
    while True:
        params = {"format": "chatlab", "keyword": keyword, "limit": 200}
        if cursor:
            params["cursor"] = cursor
        data = http_json(base, "/api/v1/sessions", token, params)
        for s in data.get("sessions") or []:
            sid = s.get("id") or s.get("username")
            if not sid:
                continue
            out.append(
                {
                    "id": sid,
                    "name": s.get("name") or s.get("displayName") or "",
                    "type": s.get("type"),
                    "lastMessageAt": s.get("lastMessageAt") or s.get("lastTimestamp") or 0,
                }
            )
        page = data.get("page") or {}
        nxt = page.get("nextCursor")
        if not page.get("hasMore") or not nxt or nxt == cursor:
            break
        cursor = nxt
    return out


def pick_session(sessions: list[dict], query: str, talker: str | None) -> dict:
    if talker:
        for s in sessions:
            if s["id"] == talker:
                return s
        die(f"未找到会话 ID: {talker}")
    q = query.strip()
    exact = [s for s in sessions if s["name"] == q or s["id"] == q]
    cand = exact or [s for s in sessions if q.lower() in (s["name"] or "").lower() or q in s["id"]]
    if not cand:
        die(f"没有匹配「{query}」的会话。换个群名，或先在 WeFlow / Alpha 里打开过该群。")
    cand.sort(key=lambda s: s.get("lastMessageAt") or 0, reverse=True)
    if len(cand) > 1:
        print("匹配到多个会话，使用最近活跃的一条；要用别的请加 --talker：")
        for s in cand[:8]:
            ts = s.get("lastMessageAt") or 0
            when = datetime.fromtimestamp(ts, TZ).strftime("%Y-%m-%d %H:%M") if ts else "-"
            print(f"  {s['id']}  {s['name']}  最后消息 {when}")
    return cand[0]


def fetch_chatlab(base: str, token: str, talker: str, start: int | None, end: int | None) -> dict:
    """ChatLab pull. since is exclusive, end is inclusive. Page with sync.nextSince only."""
    all_msgs = []
    members: dict[str, dict] = {}
    meta = {}
    chatlab = {}
    since = (start - 1) if start else None
    seen_since = set()
    while True:
        params = {"limit": PAGE}
        if since is not None:
            params["since"] = str(since)
        if end is not None:
            params["end"] = str(end)
        path = "/api/v1/sessions/" + urllib.parse.quote(talker, safe="") + "/messages"
        data = http_json(base, path, token, params)
        meta = data.get("meta") or meta
        chatlab = data.get("chatlab") or chatlab
        for m in data.get("members") or []:
            pid = m.get("platformId")
            if pid:
                members[pid] = {**members.get(pid, {}), **m}
        batch = data.get("messages") or []
        all_msgs.extend(batch)
        if len(all_msgs) > 200000:
            die("消息超过 20 万条，缩小时间范围后再导。")
        sync = data.get("sync") or {}
        if not sync.get("hasMore"):
            break
        nxt = sync.get("nextSince")
        if nxt is None:
            break
        nxt = int(nxt)
        if nxt in seen_since or (since is not None and nxt <= since):
            print("分页没有前进，已停止。缩小时间范围后重试。", file=sys.stderr)
            break
        seen_since.add(nxt)
        since = nxt
    all_msgs.sort(key=lambda m: m.get("timestamp") or 0)
    merged = enrich_members(list(members.values()), fetch_group_members(base, token, talker))
    return {"chatlab": chatlab, "meta": meta, "members": merged, "messages": all_msgs}


def fetch_group_members(base: str, token: str, talker: str) -> list[dict]:
    for params in ({"talker": talker}, {"chatroomId": talker}):
        try:
            data = http_json(base, "/api/v1/group-members", token, params, timeout=60)
        except ApiError as e:
            print(f"群成员接口跳过（{params}）: {e}", file=sys.stderr)
            continue
        members = data.get("members") or []
        if members:
            return members
    return []


def enrich_members(chat_members: list[dict], group_members: list[dict]) -> list[dict]:
    by_id: dict[str, dict] = {}
    for m in chat_members:
        pid = m.get("platformId")
        if pid:
            by_id[pid] = dict(m)
    for gm in group_members:
        pid = gm.get("wxid") or gm.get("platformId")
        if not pid:
            continue
        row = by_id.get(pid, {"platformId": pid})
        if not row.get("accountName"):
            row["accountName"] = gm.get("displayName") or gm.get("nickname") or gm.get("accountName") or ""
        nick = gm.get("groupNickname") or ""
        if nick and not row.get("groupNickname"):
            row["groupNickname"] = nick
        url = gm.get("avatarUrl") or gm.get("avatar") or ""
        if url and not row.get("avatar"):
            row["avatar"] = url
        by_id[pid] = row
    return list(by_id.values())


def write_jsonl(payload: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    header = {"_type": "header", "chatlab": payload.get("chatlab") or {}, "meta": payload.get("meta") or {}}
    lines.append(json.dumps(header, ensure_ascii=False))
    for m in payload.get("members") or []:
        row = dict(m)
        row["_type"] = "member"
        lines.append(json.dumps(row, ensure_ascii=False))
    for m in payload.get("messages") or []:
        row = dict(m)
        row["_type"] = "message"
        lines.append(json.dumps(row, ensure_ascii=False))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description="Export a WeFlow / Alpha group to ChatLab jsonl")
    ap.add_argument("--group", required=True, help="群名或会话 ID 片段")
    ap.add_argument("--talker", help="精确会话 ID，如 xxx@chatroom")
    ap.add_argument("--start", help="开始时间 YYYY-MM-DD 或 YYYY-MM-DD HH:MM")
    ap.add_argument("--end", help="结束时间，日期会算到当天 23:59:59")
    ap.add_argument("--out-dir", help="导出目录，默认 E:\\Downloads\\texts\\群聊_{名}-{id}")
    ap.add_argument("--base")
    ap.add_argument("--host")
    ap.add_argument("--port", type=int)
    ap.add_argument("--token")
    args = ap.parse_args()

    base, token = resolve_api(args)
    try:
        health = http_json(base, "/health", "")
        if health.get("status") != "ok":
            die("HTTP API /health 不是 ok。")
        sessions = list_sessions(base, token, args.group)
        sess = pick_session(sessions, args.group, args.talker)
        talker = sess["id"]
        name = sess["name"] or args.group

        start_ts = parse_when(args.start, False)
        end_ts = parse_when(args.end, True)
        if not start_ts and not end_ts:
            today = datetime.now(TZ).strftime("%Y-%m-%d")
            start_ts = parse_when(today, False)
            end_ts = parse_when(today, True)
            print(f"未指定时间，默认今天 {today} 00:00–23:59")

        payload = fetch_chatlab(base, token, talker, start_ts, end_ts)
    except ApiError as e:
        die(str(e), e.code)

    n = len(payload.get("messages") or [])
    if n == 0:
        die("该时间段没有消息。核对群名和起止时间。", 2)

    sid = short_id(talker)
    folder = Path(args.out_dir) if args.out_dir else Path(r"E:\Downloads\texts") / f"群聊_{safe_name(name)}-{sid}"
    jsonl = folder / f"群聊_{safe_name(name)}-{sid}.jsonl"
    write_jsonl(payload, jsonl)
    print("group", name)
    print("talker", talker)
    print("messages", n)
    print("members", len(payload.get("members") or []))
    print("jsonl", jsonl)


if __name__ == "__main__":
    main()
