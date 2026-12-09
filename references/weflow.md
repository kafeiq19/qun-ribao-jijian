# WeFlow / Alpha 导出

日报默认先走本机 HTTP API，写成 ChatLab jsonl。WeFlow 和升级后的 Alpha 都用这一套。

## 前置

1. 桌面端开着。Alpha 常见路径 `D:\Program Files\Alpha\Alpha.exe`；旧版 `D:\Program Files\WeFlow\WeFlow.exe`。
2. 打开本机 HTTP API，默认 `http://127.0.0.1:5031`。
   - Alpha：设置 → 接口与集成 → 本机 HTTP API → 端口 `5031` →「保存并启动」
   - 旧版 WeFlow：设置 → API 服务 → 启动服务
3. 访问令牌：
   - 优先环境变量 `WEFLOW_TOKEN` 或 `ALPHA_HTTP_TOKEN`
   - 旧版明文在 `%APPDATA%\weflow\WeFlow-config.json` 的 `httpApiToken`，脚本会自己读
   - Alpha 把令牌加密保存，配置文件里没有明文。到设置页复制，放进环境变量再跑

不要把令牌写进 skill 仓库、命令参数或提交。

脚本访问 `127.0.0.1` 时不走系统代理。开着代理时，直连 localhost 会得到 502。

## 命令

```bash
python scripts/export_weflow.py --group "天津分潭" --start 2026-09-27 --end 2026-09-28
```

- `--group`：群名片段或会话 ID
- `--talker`：重名时指定 `xxx@chatroom`
- `--start` / `--end`：`YYYY-MM-DD` 或 `YYYY-MM-DD HH:MM`；只有日期时 end 算到 23:59:59
- 都不传时间：导出**今天**（东八区）
- 默认写到 `E:\Downloads\texts\群聊_{群名}-{短id}\群聊_{群名}-{短id}.jsonl`

同名群取**最近一条消息最新**的会话，并在 stdout 列出候选。

## 脚本怎么拉

会话列表：`GET /api/v1/sessions?format=chatlab`。有下一页时用 `page.nextCursor` 作 `cursor`。

消息只走 ChatLab 拉取：`GET /api/v1/sessions/{session_id}/messages`。

- `since` 不含该秒，`end` 含该秒。日期下界会减 1 秒，避免丢掉 00:00:00。
- `limit` 5000。`sync.hasMore` 为真时，下一页只带 `sync.nextSince` 当 `since`，不要再带 `offset`。
- 不要改走 `GET /api/v1/messages?format=chatlab`。Alpha 对这组参数返回 400 `request.data_arguments_invalid`，而且返回的也不是 ChatLab jsonl。

群成员头像：`GET /api/v1/group-members?talker=`（不行再试 `chatroomId`）。`username` 会 400。ChatLab 消息页里的成员只有 `accountName` 和 `platformId`，头像和群昵称从群成员接口补上。这个接口失败不影响 jsonl，只是卡片没有头像。

## 失败时

| 现象 | 处理 |
|---|---|
| 连不上 5031 | 打开 Alpha 或 WeFlow，按上面的菜单启动本机 HTTP API，窗口保持开着 |
| 502 | 先确认 API 已启动。脚本已绕过代理；若仍是 502，看 Alpha 是否锁了屏或内部服务没起来 |
| 401/403 | 核对 `WEFLOW_TOKEN` / `ALPHA_HTTP_TOKEN`。Alpha 要在设置里复制令牌 |
| 400 `data_arguments_invalid` | 仍在打旧的 `/api/v1/messages`。用本目录的 `export_weflow.py`，不要另写临时导出 |
| 匹配到多个会话 | 加 `--talker` |
| 0 条消息 | 核对时间段；该群需在客户端里能打开 |

用户已经给了现成 jsonl / 导出目录时，跳过本步。
