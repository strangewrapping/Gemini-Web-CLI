# Gemini Web Bridge CLI — 本机部署与脱敏接入备忘（Deploy Handoff）

> 本文档仅供外部控制面（如 `agent-console`）或其他会话只读参考，**已完全脱敏**，不包含任何 Bearer Token、Cookie、账号邮箱或个人凭据。

---

## 1. 部署路径与运行环境

| 项目 | 值 |
| --- | --- |
| 仓库 / 安装目录 | `D:\Documents\gemini-web-bridge-cli` |
| 仓库版本 | `v1.4.3`（commit `ffa7f8f`，扩展版本 `1.3.14`） |
| 隔离 venv Python | `D:\Documents\gemini-web-bridge-cli\venv\Scripts\python.exe`（Python `3.11.8`） |
| 默认隔离浏览器 | Google Chrome（已修改 `scripts/Start-Engine.ps1` 与 `scripts/Switch-Profile.ps1` 默认 `-Browser "chrome"`，独立 profile 目录位于 `profiles\default`） |
| 目标定位 | 长上下文（1M）**只读**代码架构分析、Spec 评审与 Diff 审查 |

### 安全基线（已固化）
- **仅本机环回监听**：`127.0.0.1:18765`（严禁绑定 `0.0.0.0`，未配置任何公网穿透隧道）。
- **零本地写工具暴露**：未安装 `local-shell-mcp`；`config.json` 中 `mcp_prefix.mode = "manual"`、`trigger_chip = false` 且已清空默认 MCP 名称。
- **停用网页自动确认**：Chrome 扩展中的 `Google Gemini · 工具确认卡片`（Always Allow）规则已手动关闭，实测 `Always Allow Clicks = 0`。
- **静默与长上下文策略**：`check_updates = false`、`gemini_mode = "chat"`、`context_guard.auto_handoff = false`。
- **忽略规则已核验**：`.gitignore` 已忽略 `config.json`、`secrets.json`、`profiles/`、`extension/src/shared/bridge-bootstrap.js`、`venv/`、`logs/`。

---

## 2. 启动、停止与非交互调用命令（Windows PowerShell 5.1）

> 注意：Windows PowerShell 5.1 严禁使用 `&&` / `||` 连接命令。

### 2.1 启动方式
- **后台 API 常驻模式（仅启动本地桥接 + 离屏 Chrome，不占终端，推荐供 `agent-console` 调用）**：
  ```powershell
  powershell -NoProfile -ExecutionPolicy Bypass -File 'D:\Documents\gemini-web-bridge-cli\scripts\Start-Engine.ps1' -OffScreen
  ```
- **交互式 TUI 模式（启动桥接 + 离屏 Chrome + 终端 CLI；退出 CLI 时自动停止全部进程）**：
  ```powershell
  powershell -NoProfile -ExecutionPolicy Bypass -File 'D:\Documents\gemini-web-bridge-cli\scripts\Launch-All.ps1'
  ```

### 2.2 停止方式
- **优雅停止桥接服务 + 独立 Chrome 窗口（不影响日常 Chrome）**：
  ```powershell
  powershell -NoProfile -ExecutionPolicy Bypass -File 'D:\Documents\gemini-web-bridge-cli\scripts\Stop-All.ps1'
  ```
- **仅停止桥接守护进程**：
  ```powershell
  powershell -NoProfile -ExecutionPolicy Bypass -File 'D:\Documents\gemini-web-bridge-cli\scripts\Stop-Bridge.ps1'
  ```

### 2.3 非交互单次 CLI 调用（支持 stdin 管道）
```powershell
& 'D:\Documents\gemini-web-bridge-cli\venv\Scripts\python.exe' -m bridge.cli -p "用一句话总结要点" --json
```
返回 JSON 结构：`{"ok": true, "answer": "...", "thoughts": "..."}`。

---

## 3. 监听地址、鉴权与代理注意事项

| 项目 | 说明 |
| --- | --- |
| 监听地址与端口 | `http://127.0.0.1:18765` |
| OpenAI 兼容 Base URL | `http://127.0.0.1:18765/v1` |
| 监听配置文件 | `D:\Documents\gemini-web-bridge-cli\config.json`（键：`host`、`port`） |
| Bearer Token 文件路径 | `D:\Documents\gemini-web-bridge-cli\secrets.json` |
| Token JSON 键名 | `bridge_token`（运行时动态读取，**切勿硬编码或打印值**） |
| 鉴权方式 | `Authorization: Bearer <bridge_token>`（亦兼容 `x-goog-api-key: <bridge_token>`；注意调用 `GET /v1/models` 时请使用 `Authorization: Bearer` 以获得标准 OpenAI 列表格式） |
| **本机代理绕过（重要）** | 调用方请求 `127.0.0.1:18765` 时**必须显式绕过系统代理**（如 Python `urllib.request.ProxyHandler({})`、`httpx.Client(trust_env=False)`、Node/环境变量 `NO_PROXY=127.0.0.1,localhost`），避免本机环回流量误入代理客户端。 |

---

## 4. 实测可用 HTTP 端点与模型 ID 列表

### 4.1 端点清单
| 方法与路径 | 鉴权 | 用途与实测状态 |
| --- | --- | --- |
| `GET /api/health` | 无（仅本机环回） | 健康检查，返回 `ok`、`extension_connected`、`busy`、`active_profile`、`uptime_s` |
| `GET /api/state` | 无（仅本机环回） | 完整状态快照（当前网页模型、思考深度、会话计数、本地用量账本） |
| `GET /v1/models` | Bearer Token | **已实测 HTTP 200（0.01s）**，返回 OpenAI `list` 格式模型清单 |
| `POST /v1/chat/completions` | Bearer Token | **已实测 HTTP 200**，支持 `stream: false` 与 `stream: true`（SSE `[DONE]`） |
| `POST /api/session/new` | 无（仅本机环回） | 打开新的 Gemini Web 空白对话并重置会话计数 |
| `POST /api/models/list` / `POST /api/models/switch` | 无（仅本机环回） | 查询或切换 Gemini 网页端当前激活的真实模型 |
| `POST /api/thinking/switch` | 无（仅本机环回） | 查询或切换网页端思考深度（`low` / `medium` / `high`） |
| `POST /api/turn/stop` | 无（仅本机环回） | 中止当前网页端生成并释放会话锁 |
| `POST /api/shutdown` | Bearer Token | 优雅关闭本地桥接进程（繁忙时需传 `{"force": true}`） |

### 4.2 模型 ID 列表与网页端映射
- **`GET /v1/models` 实测返回 ID**：
  - `gemini-web`（**推荐默认使用**）
  - `gemini-4-neon-medium`
  - `gemini-4-hydrogen-low`
  - `gemini-3.6-flash`
  - `gemini-2.5-pro`
  - `gemini-2.5-flash`
- **映射规则**：上述 ID 均为桥接别名，响应会原样回显请求的 `model` 字段，但**实际推理模型取决于 Gemini 网页端当前选中的模型**。
  - 本机网页端 `/model` 实测可用模型：`自动`、`日常帮助 — Helium`、`更深入的分析 — Neon`（当前激活）、`代码和复杂工作 — Carbon`。
  - 本机网页端 `/think` 实测可用思考深度：`自动`、`低`、`中`、`高`。
- **避坑**：**严禁传入包含 `flash-lite` 子串的模型 ID**（如 `gemini-3.1-flash-lite-preview`），服务端会将其识别为辅助标题请求并本地短回路返回，不会送入 Gemini 网页端。

---

## 5. 请求体 / 响应体格式与实测性能

### 5.1 请求体说明（`POST /v1/chat/completions`）
- **标准 OpenAI 字段**：
  - `model`：推荐 `"gemini-web"`。
  - `messages`：支持 `system`、`developer`、`user`、`assistant`、`tool` 角色，以及 Base64 Data URI 形式的 `image_url` / `video_url`。
  - `stream`：`false`（非流式）或 `true`（SSE 流式）。
  - `stream_options`：`{"include_usage": true}` 可在流式结束帧附带估算 `usage`。
- **`system` 消息支持**：
  - **支持**。合并后在首轮（或重建历史时）作为 `[System Context]` 注入。
  - **大小限制**：超过 **24 KB** 会被服务端直接丢弃；超过 **12,000 字符** 会被截断。建议保持 `system` 精简（< 10 KB），将大型代码文件、Spec 与 Diff 放入 `user` 消息。
- **推荐可选控制字段（桥接扩展，适用于无状态外部调用）**：
  - `"x_ephemeral": true`（或请求头 `X-Bridge-Ephemeral: true`）：自动新开空白会话执行，并在完成后自动删除临时会话，避免不同评审任务上下文串味。
  - `"x_guarded_mcp": true` + `"x_mcp_prefix": "off"` + `"x_allow_local_attachments": false` + `"x_preferred_mode": "chat"`：强制纯文本只读防护；若服务繁忙会返回标准 HTTP `409 Conflict`（而非文本提示）。

### 5.2 响应体与 `reasoning_content` 支持
- **`reasoning_content`**：**条件支持**。
  - 当 Gemini 网页端输出思考过程时：非流式返回在 `choices[0].message.reasoning_content`，流式返回在 `choices[0].delta.reasoning_content`。
  - 当该轮未产生可见思考块时（例如极简回答），`reasoning_content` 键会被省略。
- **非流式响应示例（基于实测结构）**：
  ```json
  {
    "id": "chatcmpl-xxxxxxxxxxxxxxxxxxxxxxxx",
    "object": "chat.completion",
    "created": 1798135740,
    "model": "gemini-web",
    "choices": [
      {
        "index": 0,
        "message": {
          "role": "assistant",
          "content": "OK"
        },
        "finish_reason": "stop"
      }
    ],
    "usage": {
      "prompt_tokens": 6,
      "completion_tokens": 1,
      "total_tokens": 7
    }
  }
  ```
- **流式响应（`stream: true`）**：标准 SSE 帧 `data: {...}\n\n`，`object: "chat.completion.chunk"`，增量位于 `choices[0].delta.content`（及可选 `choices[0].delta.reasoning_content`），结束帧带 `finish_reason: "stop"`（若 `include_usage: true` 则含 `usage`），以 `data: [DONE]\n\n` 收尾。

### 5.3 实测延迟参考
| 接口 / 场景 | 实测耗时 |
| --- | --- |
| `GET /v1/models` | `0.01s` |
| 非流式 `POST /v1/chat/completions`（极简回复 `OK`） | `6.50s` |
| 流式 `POST /v1/chat/completions`（极简回复 `OK`，`model=gemini-2.5-pro`） | TTFT `4.90s`，总计 `5.93s` |
| 长上下文分析 / Diff 审查（含思考过程） | 通常 `15s – 180s+`；建议客户端超时设为 `300s – 600s`（服务端 `turn_timeout_s = 600`） |

---

## 6. 已知限制与接入约束

1. **不支持原生 JSON `tools` / `tool_calls`**：请求中的 `tools` 和 `toolConfig` 会被桥接层直接丢弃，**不可**用于依赖原生 Function Calling 的自动执行代理；仅用于只读分析、Spec 评审、Diff 审查、长文档综合。
2. **单会话全局串行锁（无并发）**：服务端通过单个 `asyncio.Lock`（`turn_lock`）串行化所有网页生成请求，外部控制面必须限制 **`max_concurrency = 1`**。
3. **会话状态复用**：普通 OpenAI 请求默认续写当前网页端 Tab；如需每次评审独立无污染上下文，请传 `"x_ephemeral": true` 或在任务开始前调用 `POST /api/session/new`。
4. **模型切换不随请求参数自动生效**：`POST /v1/chat/completions` 的 `model` 字段不会自动点击网页端模型切换下拉框；如需切换 `Neon` / `Carbon` / `Helium` 或思考深度，请通过 CLI（`/model`、`/think`）或本地接口 `POST /api/models/switch`、`POST /api/thinking/switch` 预设。
5. **官方配额查询限制**：本机实测 `GET /usage` / `POST /api/usage/refresh` 返回 `Usage limits section not found in Settings menu`（当前账号/页面未暴露官方 Usage limits 面板）。`GET /api/state` 中的 `usage.rolling_5h` / `usage.today` 与响应 `usage` 均为本地启发式估算计数。
6. **登录态与风控边界**：底层通过本机 Chrome 扩展与 `gemini.google.com` 交互；禁止高频率无人值守轮询以免触发 CAPTCHA 或限流。若 `/api/health` 显示 `extension_connected: false` 或返回登录过期错误，需人工运行 CLI `/browser show` 在可见 Chrome 窗口处理登录或人机验证。
7. **长回复流式末尾去重注意**：交互式 `/review` 实测中曾偶发 DOM reflow 导致末尾段落重复拼接一次；调用方若处理超长生成结果可留意校验。

---

## 7. 推荐的 `agent-console/config/model_profiles.json` 配置片段

> 请按 `agent-console` 实际使用的配置 Schema 调整字段名；**Token 务必通过文件/环境变量动态加载，切勿将真实 `bridge_token` 写入任何版本控制文件。**

```json
{
  "gemini-web-1m-readonly": {
    "display_name": "Gemini Web Bridge (1M Readonly Reviewer)",
    "provider": "openai-compatible",
    "base_url": "http://127.0.0.1:18765/v1",
    "model": "gemini-web",
    "api_key_source": {
      "type": "json_file",
      "path": "D:/Documents/gemini-web-bridge-cli/secrets.json",
      "key": "bridge_token"
    },
    "context_window": 1000000,
    "max_output_tokens": 65536,
    "timeout_seconds": 600,
    "max_concurrency": 1,
    "bypass_system_proxy": true,
    "stream": true,
    "capabilities": {
      "tools": false,
      "function_calling": false,
      "reasoning_content": true,
      "vision_base64": true,
      "system_prompt_max_bytes": 24000
    },
    "extra_headers": {
      "X-Bridge-Ephemeral": "true"
    },
    "extra_body": {
      "x_guarded_mcp": true,
      "x_mcp_prefix": "off",
      "x_allow_local_attachments": false,
      "x_preferred_mode": "chat",
      "x_ephemeral": true
    },
    "recommended_tasks": [
      "long_context_architecture_analysis",
      "spec_review",
      "git_diff_review"
    ],
    "health_check": {
      "url": "http://127.0.0.1:18765/api/health",
      "expect_fields": {
        "ok": true,
        "extension_connected": true
      }
    }
  }
}
```
