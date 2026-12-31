# Gemini Web CLI

<p align="left">
  <img src="https://img.shields.io/badge/Version-v1.5.33-2563eb" alt="Version v1.5.33" />
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-22c55e" alt="MIT License" /></a>
  <img src="https://img.shields.io/badge/Platform-Windows%2010%2F11%20%7C%20macOS%20%7C%20Linux-0ea5e9" alt="Windows 10/11 | macOS | Linux" />
  <img src="https://img.shields.io/badge/Python-3.10%2B-3b82f6" alt="Python 3.10+" />
  <img src="https://img.shields.io/badge/OpenAI%20API-127.0.0.1%20Local-8b5cf6" alt="OpenAI Local API" />
  <img src="https://img.shields.io/badge/No%20Cookie%20Scraping-Not%20a%20Reverse%20Proxy-14b8a6" alt="Not a Reverse Proxy" />
</p>

> 把你的 **Gemini 网页端订阅**（`https://gemini.google.com/app`）变成全屏真彩、零 API 额外计费的本地终端 CLI —— 集成 **暗黑霓虹 / 明亮暖纸双主题全屏 TUI**、**终端内真彩看图与大文件直链下载卡**、**三选项交互权限审批**、**排队与 `Alt+S` 插话改向**、**智能 MCP 链路监控**、**新粗野风格伴生小窗（`/ui`）** 以及 **本机 OpenAI `/v1` 兼容接口**。

---

## 界面实拍

### 1. 全屏真彩 TUI 主界面
像素掌机徽标、版本与连接信息、工作区与记忆策略摘要、可折叠代码与媒体卡片，以及常驻底栏（实时显示权限模式、当前模型、模式与思考深度、上下文负载、官方余量与 MCP 链路状态）：

![全屏 TUI 主界面](docs/images/tui-main.png)

### 2. 按需唤起的新粗野风格伴生控制窗（`/ui`）
平时隐藏，在 CLI 输入 `/ui` 唤起——支持**窗口原生置顶图钉**（自动记忆置顶状态）、明暗双主题与中英切换；左侧为账号/模型/思考深度/Chat↔Task 与上下文滚存阈值滑块，右侧为官方配额/本地账本、MCP 连接与开关面板及输入文件暂存区：

<p align="center">
  <img src="docs/images/ui-control.png" alt="伴生小窗：控制中心与会话上下文" width="380" />
  &nbsp;&nbsp;
  <img src="docs/images/ui-mcp.png" alt="伴生小窗：配额账本、MCP 与文件暂存区" width="380" />
</p>

---

## 核心特性一览

| 模块 | 实际能力说明 |
| --- | --- |
| **全屏真彩 TUI（`bridge/tui/`）** | 暗黑霓虹 / 明亮暖纸实时无损切换（`/theme`，与 `/ui` 双向同步）；超过 5 行自动折叠的语法高亮代码卡（`❏` 一键复制）；CJK 精准拖选复制；输入行全宽荧光条；截图、PDF、文件与长文本直接 `Ctrl+V` / `Alt+V` / 右键粘贴为标签。 |
| **终端看图与大文件下载卡** | 网页生成图片自动落盘并在终端内渲染 **24 位真彩半块预览**（无需安装 Pillow，支持 `[↗]` 看原图 / `[↓]` 存至下载）；PDF / PPT / Word / Excel / ZIP 等文件在生成时即绑定真实下载直链，点 `[↓ 下载]` 通过浏览器原生下载接口后台直下，无需点网页；随时 `/preview <路径>` 预览本地文件。 |
| **交互审批、排队与插话** | 权限模式支持 `[只读]` → `[询问]` → `[自动]`（`Shift+Tab` 切换）；`[询问]` 模式下终端弹出三选项交互选择器（`↑`/`↓` + `Enter`、`1-3` 或鼠标点击，等待审批不超时，停止任务先自动拒权再停流）；生成期间支持 `Enter` 排队与 **`Alt+S` / `/steer` 立即打断插话**。 |
| **智能 MCP 链路与会话记忆** | 底栏实时监控三段真实 MCP 链路（`●MCP可用` / `●MCP就绪` / `●MCP未检测` / `●MCP目录错位` / `●MCP网页缺失` / `●MCP需重授权` / `●MCP离线` / `●MCP已关`），支持总开关（`/mcp on|off`）、网页 `@` 列表实测（`/mcp check`）与 `smart`（自动按需）/ `manual`（严格手动）两档；按对话 ID 持久化上下文负载，防重启清零与跨对话串台；达阈值自动压缩滚存（`/compact`）并归档至 `handoffs/`。 |
| **伴生控制窗与后台静默** | `/ui` 支持 Windows 原生置顶（图钉按钮 + 重启自动恢复）与双行不拥挤顶栏；后台浏览器通过 `WS_EX_TOOLWINDOW` 离屏隐藏防 Chromium 降频；官方额度复用单个固定常驻标签页（`pinned`）静默刷新，不反复开关标签页、不抢焦；内置侧边栏断连检测、长文本原子粘贴与提交确认防误判。 |
| **本地回环接口与长任务** | 暴露本机 `127.0.0.1:18765/v1` OpenAI 兼容接口（SSE 流、`reasoning_content`、Base64 图片）与 `-p --json` 管道模式；支持 `/goal` 多轮长任务闭环、`/plan` 只读规划、`/review` Diff 审查与 `/rewind` Git 快照。 |

---

## 快速安装与日常更新

> [!TIP]
> **Windows PowerShell 5.1 一键安装** — 仅在项目目录内创建独立 `venv/`、安装依赖、生成 `config.json` 与桌面快捷方式，绝不污染系统环境：

```powershell
git clone https://github.com/strangewrapping/Gemini-Web-CLI.git; cd Gemini-Web-CLI; powershell -NoProfile -ExecutionPolicy Bypass -File '.\Install.ps1' -CreateDesktopShortcut
```

- **启动 / 停止**：双击桌面 **`Gemini-Web-CLI`** 或仓库根目录 **`一键启动-Gemini网页CLI.cmd`**；如需全部关闭，双击 **`一键停止全部.cmd`** 或在 CLI 输入 `/exit`。
- **可选主题与工程守卫**：
  - 配置 Windows Terminal 霓虹配色：`powershell -NoProfile -ExecutionPolicy Bypass -File '.\Configure-WT-NeonTheme.ps1'`
  - 安装 Git 提交前守卫（拦截凭据泄漏与超 30 KB 单文件）：`powershell -NoProfile -ExecutionPolicy Bypass -File '.\scripts\Install-GitHooks.ps1'`
  - 运行全量测试：`$env:PYTHONUTF8 = '1'; & '.\venv\Scripts\pytest.exe' -q`
- **macOS / Linux**：支持通过 `./install.sh` 初始化，并由 `scripts/mac/` 或 `scripts/linux/` 下的脚本启动与停止。

> [!NOTE]
> **日常拉取代码更新（100% 保留 `profiles/`、`config.json`、`secrets.json`）** — 本项目已移除自动联网检查上游版本功能，需要同步代码时直接通过 Git 拉取即可：

```powershell
git pull --ff-only origin main; .\venv\Scripts\pip.exe install -r requirements.txt
```
若本次更新改动了 `extension/` 目录，在 CLI 输入 **`/reload`** 即可一键热重载扩展（或在 `chrome://extensions` 点击刷新）。

---

## 首次使用 3 步上手

### 环境要求
- **Windows 10 / 11**（推荐 Windows Terminal + PowerShell 5.1+）、**macOS** 或 **Linux**
- **Python 3.10+** · **Google Chrome** 或 **Microsoft Edge**

### 操作步骤
1. **启动并登录**：双击 **`一键启动-Gemini网页CLI.cmd`**，在终端输入 **`/browser show`** 唤出专用浏览器窗口，登录 `https://gemini.google.com/app`。
2. **加载内置扩展（仅首次一次）**：在专用浏览器打开 `chrome://extensions`（Edge 为 `edge://extensions`）→ 开启 **开发者模式** → **加载已解压的扩展程序** → 选择仓库内的 **`extension/`** 目录。
3. **隐身回后台开始使用**：切回 CLI 输入 **`/browser hide`** 隐藏窗口，即可直接对话、联网、看图或接入 MCP。

```text
╭─ 高频交互速览 ───────────────────────────────────────────────────────────────╮
│ • 截图 / 文档 / 长文本：直接 Ctrl+V / Alt+V / 输入框右键粘贴为标签           │
│ • 终端看图与大文件：网页出图自动真彩预览；输入 /preview <路径> 预览本地文件  │
│ • 排队与插话：生成中按 Enter 排队，按 Alt+S 或 /steer 立即打断并插话改向     │
│ • 快捷控制：Shift+Tab 切权限 · Ctrl+T 看思考 · F2 切轨迹 · 双击 Esc 打断任务 │
╰──────────────────────────────────────────────────────────────────────────────╯
```

---

## 系统架构与真实模块划分

全仓代码按单一职责拆分为 `<30 KB` 模块化分层，各层职责与实际通信路径如下：

```mermaid
flowchart TB
    subgraph UI_LAYER["1. 本地交互入口"]
        TUI["全屏真彩 TUI (bridge/tui/)\nsession · transcript · bars\ncode_cards · media_cards · clipboard"]
        PANEL["伴生控制小窗 (bridge/static/)\napp · controls · media-panel · i18n-data\nhttp://127.0.0.1:18765 (支持原生置顶)"]
        EXT_CLIENT["OpenAI /v1 客户端 & 管道模式\npython -m bridge.cli -p ... --json"]
    end

    subgraph SRV_LAYER["2. 本地 FastAPI 桥接服务 (bridge/srv/ · 127.0.0.1:18765)"]
        ROUTES["HTTP / SSE 路由层\nroutes_api · routes_llm\nroutes_session · routes_media\nbrowser_vis · companion_pin"]
        ENGINE["回合流控与会话引擎\nturn_engine · stream_core\nsession_store · handoff"]
        FEAT["特性与链路监测\nmcp_health · bridge/features/\n(goal / plan / review / rewind)"]
    end

    subgraph EXT_LAYER["3. Chrome / Edge MV3 扩展 (extension/)"]
        BG["后台 Service Worker\nbridge-ws · bridge-ws-commands\nbridge-ws-usage (单个固定常驻用量页)\nbridge-ws-media (chrome.downloads)"]
        DOM["页面 DOM 引擎 (content/bridge/)\ndom-composer (原子粘贴) · dom-media (直链捕获)\ndom-approval (三态审批) · dom-mode-health\ndom-turn-stream · dom-models · dom-conversations"]
    end

    subgraph REMOTE["4. 用户自有网页会话与可选外部工具"]
        WEB["Gemini 网页端\ngemini.google.com/app\n(官方登录态 · 零 Cookie 抓取)"]
        MCP["可选外部独立 MCP\n如 local-shell-mcp +\nTailscale Funnel / Cloudflare Tunnel"]
    end

    TUI <-->|"SSE 流事件 (文本/思考/审批/图片/文件)"| ROUTES
    PANEL <-->|"REST + /ws/companion"| ROUTES
    EXT_CLIENT <-->|"/v1/chat/completions + Token"| ROUTES
    ROUTES <--> ENGINE
    ENGINE <--> FEAT
    ENGINE <-->|"/ws/extension (本地随机 Token)"| BG
    BG <-->|"tabs / runtime / downloads"| DOM
    DOM <-->|"原生 @Chip · 审批按钮 · 响应流"| WEB
    WEB -.->|"自定义关联应用 (可选)"| MCP
```

---

## 命令、上下文提及与快捷键速查

### 常用斜杠命令

| 命令 | 分类 | 功能说明 |
| --- | --- | --- |
| **`/clear`** / **`/cls`** | 会话 | 清屏并新建空白网页对话 / 仅清屏（`/clear screen` 同 `/cls`，不重置网页会话） |
| **`/compact`** / **`/context`** | 会话 | 压缩滚存上下文并交接到新会话（支持 `status` / `threshold` / `retain` / `auto` / `archive` / `delete` / `resume`）/ 查看内存与策略 |
| **`/resume`** / **`/history`** | 会话 | 列出最近 25 条网页端历史对话，输入序号（如 `/resume 1`）或关键词无缝续接 |
| **`/model`** / **`/think`** / **`/mode`** | 模型 | 模糊切换网页模型、思考深度（`low`/`medium`/`high`/`auto`）或 `chat` / `task` 模式 |
| **`/permissions`** / **`Shift+Tab`** | 权限 | 切换权限模式：**`[只读]`** → **`[询问]`**（三选项交互审批）→ **`[自动]`** |
| **`/preview [路径]`** | 媒体 | 预览最近生成的图片/文件卡片，或直接终端内预览指定本地图片、PDF、办公文档 |
| **`/mcp`** / **`/lsm`** | MCP | 管理本地单机 MCP（`on|off`/`check`/`status`/`mode smart|manual`/`url`/`pin`/`token`/`start`/`restart`/`stop`）或 `/mcp <指令>` 本轮调工具 |
| **`/usage`** / **`/status`** | 监控 | 同步官方额度并查看本地 5h/今日账本（同 `/cost`）/ 查看桥接与页面健康诊断（同 `/doctor`） |
| **`/goal <目标>`** / **`/plan <任务>`** | 研发 | 多轮自主长任务闭环（`--verify`、`--max`、`resume`）/ 只读规划（`/plan run` 执行） |
| **`/review`** / **`/rewind`** | Git | 一键审查当前 Git 未提交 Diff / 非侵入 Git 安全快照保存、列表与回滚（同 `/checkpoint`） |
| **`/cd`** / **`/pwd`** / **`/init`** / **`/memory`** | 工作区 | 切换只读分析目录（同 `/add-dir`）/ 查看当前目录 / 生成 `GEMINI.md` / 开关项目记忆注入 |
| **`/commands`** / **`/web`** / **`/raw`** | 工具 | 查看 `.gemini-bridge/commands/*.md` 自定义命令 / 强制原生联网搜索 / 本轮跳过 `@MCP` |
| **`/ui`** / **`/browser`** / **`/reload`** | 窗口 | 唤起伴生小窗 / 显隐或重启后台浏览器（`show`/`hide`/`start`）/ 一键热重载扩展 |
| **`/theme`** / **`/lang`** / **`/copy`** | 体验 | 切换暗黑霓虹与明亮暖纸主题 / 切换中英文 / 复制回复、代码块或提问 |
| **`/steer`** / **`/queue`** / **`/tui classic`** / **`/exit`** | 控制 | 生成中立即插话改向 / 查看或清理排队消息 / 切回经典模式 / 退出并关闭全部进程 |

### 上下文提及（无需 MCP）与快捷键

| 语法 / 快捷键 | 功能说明 |
| --- | --- |
| **`@file:<路径>`** / **`@dir:<路径>`** / **`@repo`** | 注入单个源码文件 / 只读打包指定目录或当前工作区（自动跳过密钥与二进制） |
| **`@git`** / **`@img:<路径>`** / **`@video:<路径>`** | 注入 `git status + diff` / 附加本地图片 / 附加本地视频（`.mp4`/`.webm` ≤25 MB） |
| **`Ctrl+V`** / **`Alt+V`** / **输入框右键** | 剪贴板截图、文件、PDF 或长文本自动折叠为附件标签 |
| **`Enter`**（生成中） / **`Alt+S`** | 将新消息加入待发队列 / 立即打断当前生成并插话改向 |
| **`↑`/`↓` + `Enter`** 或 **`1-3`** / **点击** | 在终端三选项权限审批栏中选择「允许一次 / 始终允许 / 拒绝执行」 |
| **`Ctrl+T`** / **`F2`**（或 `Ctrl+O`） | 打开多轮思考轨迹查看层（`←`/`→` 翻轮）/ 切换轨迹显示模式（折叠 / 隐藏 / 展开） |
| **`双击 Esc`** / **`拖选 + Ctrl+C`** / **`Shift+Enter`** | 确认打断当前任务 / 复制选中文本 / 多行换行（同 `Alt+Enter`、`Ctrl+J`） |

---

## 连接 MCP 工具与本机 OpenAI `/v1` 接口

### 1. 连接 MCP 工具（不锁定特定服务端）
只要能在 Gemini 网页端「自定义 → 关联应用」挂载的 MCP 均可直接使用，在 `/ui` 的 **MCP 连接与开关** 卡片展开高级区修改 `应用名` 与 `气泡词` 即可热切换。

> [!IMPORTANT]
> Gemini 网页端填写的关联应用名称（例如 `Local Shell Mcp`）必须与 `/ui` 中的应用名及气泡搜索词一致，首轮 `@` 芯片才能准确命中。推荐使用 `/mcp mode smart`（新对话首轮自动唤醒，热连后自动免挂）。

如需让 Gemini 直接操作本机文件与终端，可在外部独立目录部署 `local-shell-mcp`（仅监听 `127.0.0.1`、限定工作目录、启用 Bearer Token），搭配 **Tailscale Funnel**（永久固定域名）或 **Cloudflare Tunnel** 提供 HTTPS 转发即可。

### 2. 本机 OpenAI `/v1` 接口与外部 Agent 调用
| 参数 | 配置值 |
| --- | --- |
| **Base URL** | `http://127.0.0.1:18765/v1`（仅本机回环，严禁暴露公网） |
| **API Key** | 根目录 `secrets.json` 中的 `bridge_token`（支持 `Bearer` 与 `x-goog-api-key`） |
| **Model** | `gemini-web`（或任意模型别名） |
| **支持端点** | `GET /v1/models`、`POST /v1/chat/completions`（流式 SSE、`reasoning_content`、多轮消息、Base64 图片） |

- **非交互管道调用**：
```powershell
Get-Content .\error.log | .\venv\Scripts\python.exe -m bridge.cli -p "定位报错根因并给出修复方案" --json
```
- **外部 Agent 模板**：仓库内置 [`examples/skill/gemini-web-assistant/SKILL.md`](examples/skill/gemini-web-assistant/SKILL.md) 供其他 Coding Agent 复用。
- **多账号隔离**：在 `/ui` 顶部「账号」栏一键新增切换，或运行 `powershell -NoProfile -ExecutionPolicy Bypass -File '.\scripts\Switch-Profile.ps1' -Profile work -Label '工作号'`。

---

## 开源项目声明与致谢

本项目为基于上游 MIT 开源项目的深度二次开发版本，特此清晰声明全部上游源码来源、可选外部工具与第三方开源依赖：

### 1. 上游基础项目与衍生说明
- **[Krittof/gemini-web-bridge-cli](https://github.com/Krittof/gemini-web-bridge-cli)**（MIT License）
  - 本仓库基于上游 `v1.4.3` 基线进行深度二次开发，重构了全屏真彩 TUI（暗黑霓虹 / 明亮暖纸双主题、可折叠代码卡、终端内看图与大文件直链下载卡、三选项权限审批、排队与 `Alt+S` 插话、智能 MCP 链路监控、会话指标持久化），并将全仓拆分为 `<30 KB` 模块化结构。
  - 移植并融合了上游 `v1.4.4`（[PR #20](https://github.com/Krittof/gemini-web-bridge-cli/pull/20) by `@Healway` 及 `f324095`）中的后台侧边栏静默断连检测、长文本原子粘贴与提交确认防误判加固。
  - `extension/` 中的网页桥接协议与自动放行基础逻辑亦继承并扩展自上述上游项目。

### 2. 可选外部配套工具（独立部署，不含在本仓库源码中）
- **local-shell-mcp** — 可选本地 Shell / 文件 MCP 服务端，用户在独立目录自行部署并按需接入。
- **Tailscale Funnel** / **Cloudflare Tunnel (`cloudflared`)** — 可选 HTTPS 穿透工具。

### 3. 核心 Python 开源依赖（见 [requirements.txt](requirements.txt)）

| 开源项目 | 许可证 | 用途 |
| --- | --- | --- |
| [FastAPI](https://github.com/fastapi/fastapi) | MIT | 本地回环 REST / OpenAI `/v1` 桥接服务端 |
| [Uvicorn](https://github.com/encode/uvicorn) | BSD-3-Clause | ASGI HTTP 与 WebSocket 服务引擎 |
| [websockets](https://github.com/python-websockets/websockets) | BSD-3-Clause | 浏览器扩展与伴生小窗双向实时通信 |
| [HTTPX](https://github.com/encode/httpx) | BSD-3-Clause | CLI 流式 SSE 与本地 API 客户端 |
| [prompt_toolkit](https://github.com/prompt-toolkit/python-prompt-toolkit) | BSD-3-Clause | 全屏真彩终端 TUI 布局、快捷键与鼠标交互 |
| [Rich](https://github.com/Textualize/rich) | MIT | Markdown 表格、代码语法高亮与终端排版 |
| [python-multipart](https://github.com/Kludex/python-multipart) | Apache-2.0 | 媒体与文档文件表单上传解析 |
| [pytest](https://github.com/pytest-dev/pytest) | MIT | 单元测试、DOM 引擎测试与端到端回归验证 |

---

## 风险提示、隐私守卫与工程文档

> [!WARNING]
> **合理使用与风控提示**：本项目仅在本机 `127.0.0.1` 驱动你本人已登录的官方网页，不抓 Cookie、不走第三方中转；但浏览器自动化仍处于服务条款灰色地带，请勿高频并发轰炸或滥用无人值守任务。`/goal` 已内置轮间冷却、轮次上限与低配额自动暂停，请节制使用。本项目与 Google / Gemini 官方无任何关联。

- **隐私防泄漏**：`.gitignore` 与 `scripts/git-hooks/pre_commit_check.py` 强制拦截 `profiles/`、`secrets.json`、`config.json`、`extension/src/shared/bridge-bootstrap.js`、`logs/`、`media/`、`handoffs/`、`goals/`、`venv/` 与 `*.lnk`，防止本地凭据误提交。
- **工程文档**：[AGENTS.md](AGENTS.md)（模块地图与 Git 守卫规范） · [docs/DEPLOY_HANDOFF.md](docs/DEPLOY_HANDOFF.md)（本地 API 与运行规范）。
- **开源协议**：遵循 [MIT License](LICENSE)，详见许可证全文。
