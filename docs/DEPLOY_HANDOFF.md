# Gemini Web Bridge CLI — 部署与本地接入交接说明（已脱敏）

> 本文档面向外部本地调用方（如 `agent-console`）及本机桌面维护使用，**不含**任何令牌、Cookie、邮箱或密钥。

## 1. 本地运行布局

| 项目 | 路径 / 说明 |
| --- | --- |
| 仓库目录 | `D:\Documents\gemini-web-bridge-cli` |
| Python 虚拟环境 | `D:\Documents\gemini-web-bridge-cli\venv\Scripts\python.exe`（Python 3.11） |
| 专用浏览器配置 | Google Chrome（`profiles\default`，与日常浏览器完全隔离） |
| 本地桥接地址 | `http://127.0.0.1:18765`（仅绑定回环，绝不暴露 `0.0.0.0`） |
| OpenAI 兼容基址 | `http://127.0.0.1:18765/v1` |
| 单机 MCP 包装器 | `D:\LSM-Standalone`（独立运行的 `local-shell-mcp` + Tailscale Funnel HTTPS，位于本仓库外） |

## 2. 两种运行模式

1. **外部只读 API 模式（如 `agent-console`）**
   - 仅拉起后台桥接引擎与离屏浏览器：
     ```powershell
     powershell -NoProfile -ExecutionPolicy Bypass -File 'D:\Documents\gemini-web-bridge-cli\scripts\Start-Engine.ps1' -OffScreen
     ```
   - 运行时动态从 `D:\Documents\gemini-web-bridge-cli\secrets.json` 读取 `bridge_token` 作为 Bearer Token。
   - 调用本地回环接口时务必绕过系统代理（`trust_env=False` / `NO_PROXY=127.0.0.1,localhost`）。
   - 做隔离只读评审时传入 `"x_ephemeral": true`、`"x_guarded_mcp": true`、`"x_mcp_prefix": "off"`、`"x_allow_local_attachments": false`、`"x_preferred_mode": "chat"`。
   - 严格保持 `max_concurrency = 1`（服务端采用全局单一 `turn_lock`）。
   - 勿发送含 `flash-lite` 的模型名（该模型名用于辅助标题短回路）。

2. **独立桌面终端模式（`Gemini-Web-CLI.lnk`）**
   - 通过 Windows Terminal 配置文件启动全屏 TUI（`bridge/tui/`）、可选伴生小窗（`/ui`）、隔离 Chrome 与单机 `D:\LSM-Standalone` MCP 桥接，并在 CLI 退出时自动收尾关闭后台进程。
   - 手动一键停止全部桥接与专用 Chrome 进程：
     ```powershell
     powershell -NoProfile -ExecutionPolicy Bypass -File 'D:\Documents\gemini-web-bridge-cli\scripts\Stop-All.ps1'
     ```

## 3. 已验证的本地接口

| 接口 | 鉴权 | 说明 |
| --- | --- | --- |
| `GET /api/health` | 本机回环 | 返回 `ok`、`extension_connected`、`editor_ready`、`page_healthy`、`page_issue`、`busy`、`active_profile`、`uptime_s` |
| `GET /api/state` | 本机回环 | 返回实时完整快照（模型、思考深度、会话计数、配额、配置） |
| `GET /v1/models` | Bearer | OpenAI 兼容模型列表（`gemini-web` 等） |
| `POST /v1/chat/completions` | Bearer | 支持 `stream: true/false`、`reasoning_content`、base64 `image_url`、`system`（<24 KB） |
| `POST /api/session/new` | 本机回环 | 切换到全新空白对话并清零会话计数 |
| `POST /api/turn/stop` | 本机回环 | 拒绝挂起权限并点击网页停止按钮、释放 `turn_lock` |
| `POST /api/shutdown` | Bearer | 优雅关闭桥接服务 |

## 4. 无交互管道调用

```powershell
& 'D:\Documents\gemini-web-bridge-cli\venv\Scripts\python.exe' -m bridge.cli -p "总结当前主要改动" --json
```
成功时返回 `{"ok": true, "answer": "...", "thoughts": "..."}`（退出码 `0`）；桥接出错时返回 `{"ok": false, "error": "...", "code": "..."}`（退出码 `1`）。

## 5. 已知边界与安全规范

- `/v1/chat/completions` 会剔除原生 OpenAI JSON `tools` / `tool_calls`；MCP 工具通过 Gemini 网页端关联应用原生触发。
- `gemini.google.com/app` 超长对话偶发触发 Google 会话级兜底拒答，执行 `/clear` 切入新会话即可恢复。
- 严禁提交 `secrets.json`、`config.json`、`profiles/`、`logs/` 或 `extension/src/shared/bridge-bootstrap.js`。
