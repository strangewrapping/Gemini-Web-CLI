# Gemini Web CLI

<p align="left">
  <a href="https://github.com/strangewrapping/Gemini-Web-CLI/releases"><img src="https://img.shields.io/badge/Version-v1.5.14-2563eb" alt="Version v1.5.14" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-22c55e" alt="MIT License" /></a>
  <img src="https://img.shields.io/badge/Platform-Windows%2010%2F11%20%7C%20macOS-0ea5e9" alt="Windows 10/11 | macOS" />
  <img src="https://img.shields.io/badge/Python-3.10%2B-3b82f6" alt="Python 3.10+" />
  <img src="https://img.shields.io/badge/OpenAI%20API-127.0.0.1%20Local-8b5cf6" alt="OpenAI Local API" />
  <img src="https://img.shields.io/badge/No%20Cookie%20Scraping-Not%20a%20Reverse%20Proxy-14b8a6" alt="Not a Reverse Proxy" />
</p>

> 把你的 **Gemini 网页端订阅**（`https://gemini.google.com/app`）变成全屏真彩、零 API 额外计费的本地终端 CLI —— 支持 **终端内真彩看图与大文件直链下载卡**、**三选项交互式权限审批**、**排队与 `Alt+S` 插话改向**、**智能 MCP 链路监控**、**`/goal` 长任务闭环**、**隐身后台浏览器** 与 **本机 OpenAI `/v1` 兼容接口**。

---

## 一键部署与更新

> [!TIP]
> **新用户终端一行安装（Windows PowerShell 5.1）** — 自动创建本地 `venv`、安装依赖、生成 `config.json` 与桌面快捷方式，不污染系统环境：

```powershell
git clone https://github.com/strangewrapping/Gemini-Web-CLI.git; cd Gemini-Web-CLI; powershell -NoProfile -ExecutionPolicy Bypass -File '.\Install.ps1' -CreateDesktopShortcut
```

安装完成后，直接双击桌面 **`Gemini-Web-CLI`** 或根目录 **`一键启动-Gemini网页CLI.cmd`** 即可启动；如需全部关闭，双击 **`一键停止全部.cmd`** 或在终端输入 `/exit`。

> [!NOTE]
> **老用户一键更新（100% 保留登录态与配置）** — 绝不改动 `profiles/`、`config.json` 与 `secrets.json`：

- **CLI 内置更新**：直接输入 **`/update`**（或先输 `/update --check` 检查版本）；如扩展有更新，再输 **`/reload`** 一键热重载。
- **命令行更新（Windows PowerShell）**：
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File '.\Update.ps1'
```
- **开发者工程守卫（可选）**：启用 Git 提交前守卫（拦截凭据泄漏与超过 20 KB 的单文件）：
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File '.\scripts\Install-GitHooks.ps1'
$env:PYTHONUTF8 = '1'; & '.\venv\Scripts\pytest.exe' -q
```

---

## 核心优势：网页端订阅额度 × 现代化全屏 TUI

| 核心优势 | 你将获得什么 |
| --- | --- |
| **榨干网页端订阅额度** | 直接在终端复用已有 Google AI Pro / Ultra 网页订阅额度，**零 API Token 额外计费**；后台复用单一常驻标签页静默刷新官方 `Usage limits`，不弹窗抢焦。 |
| **全屏真彩 TUI 与双主题** | **暗黑霓虹 / 明亮暖纸**实时无损切换（`/theme`）、可折叠语法高亮代码卡（`❏` 一键复制）、CJK 精准拖选复制、输入行全宽荧光条、截图/文件/长文本 `Ctrl+V` 或右键直贴为标签。 |
| **终端看图与大文件下载卡** | 网页生成的图片自动落盘并在终端内渲染 **24 位真彩半块预览**（`[↗]` 看原图 / `[↓]` 存至下载）；PDF/PPT/Word/Excel/ZIP 在生成时即绑定下载直链，点 `[↓ 下载]` 后台直下无需点网页；随时 `/preview <路径>` 预览本地文件。 |
| **自然的人机协同交互** | 工具审批采用**三选项交互选择器**（`↑`/`↓` + `Enter` 或 `1-3`，等待审批不超时；停止任务自动先拒权再停流）；生成中支持 `Enter` 排队与 **`Alt+S` / `/steer` 立即插话改向**。 |
| **智能 MCP 链路与会话护栏** | 底栏实时显示 MCP 状态（`●MCP热连` / `●MCP待唤醒` / `●MCP需重授权` / `●MCP离线`），新对话自动唤醒、`smart` 省噪挂载；按对话 ID 持久化上下文负载，杜绝重启清零或跨对话串台。 |
| **彻底隐身的后台浏览器** | Windows 下通过 `WS_EX_TOOLWINDOW` 离屏隐藏——桌面、任务栏、Alt+Tab 均不可见且不触发 Chromium 后台降频；随时 `/browser` 唤出或隐藏，退出 CLI 自动清理全部进程。 |

---

## 界面预览

### 1. 独立终端 CLI 主界面
彩色像素徽标、折叠思考摘要、语法高亮代码卡片，以及生成期间常驻的底部状态栏（实时显示权限模式、当前模型、思考深度、上下文负载、官方余量与 MCP 链路状态）：

![CLI 主界面](docs/images/cli-main.svg)

### 2. 多轮思维轨迹查看层（`Ctrl+T`）
基于终端备用屏的零复制查看层——按 `Ctrl+T` 展开当前或历史任意一轮完整思考步骤（`←` / `→` 翻轮），按 `Esc` / `Ctrl+T` 原位返回，不刷屏、不跳视角：

![Ctrl+T 思维轨迹查看层](docs/images/trace-overlay.svg)

### 3. 按需唤起的伴生控制小窗（`/ui`）
平时完全隐藏，在 CLI 输入 `/ui` 弹出——支持多账号切换、模型/思考深度/Chat↔Task 切换、上下文自动滚存阈值滑块、官方配额监控、MCP 热切换与文件暂存区：

<p align="center">
  <img src="docs/images/companion-panel.svg" alt="伴生控制小窗" width="420" />
</p>

---

## 新手 3 步快速上手

### 环境要求
- **Windows 10 / 11**（自带 PowerShell 5.1+）或 **macOS**（Apple Silicon / Intel）
- **Python 3.10+** · **Google Chrome** 或 **Microsoft Edge**

### 第 1 步：首次登录与加载内置扩展（仅需操作一次）
1. 双击桌面 **`Gemini-Web-CLI`** 或仓库根目录 **`一键启动-Gemini网页CLI.cmd`**。
2. 在 CLI 中输入 **`/browser show`** 回车，把后台专用 Chrome / Edge 窗口显示到桌面。
3. 在打开的 `https://gemini.google.com/app` 登录你的 Google 账号。
4. 新开标签页访问 **`chrome://extensions`**（Edge 为 `edge://extensions`）→ 打开 **开发者模式** → 点击 **加载已解压的扩展程序** → 选择仓库内的 **`extension/`** 目录（二合一集成网页桥接与权限控制，仅需加载一次）。
5. 切回 CLI 输入 **`/browser hide`**，窗口立刻隐身回后台全速待命。

### 第 2 步：开箱即用（无需 MCP 即可直接开始）
```text
╭─ 常用交互速览 ───────────────────────────────────────────────────────────────╮
│ 1. 直接输入对话、/web 联网带引用、@file:<路径> 注入代码、@git 审查未提交改动 │
│ 2. 截图/文件直接 Ctrl+V 或输入框右键粘贴为标签；输入 /preview 终端内看图     │
│ 3. 任务运行中按 Enter 排队，按 Alt+S 或输入 /steer 立即打断并插话改向        │
│ 4. Shift+Tab 切权限 · Ctrl+T 看思考 · F2 切轨迹 · 双击 Esc 确认打断任务      │
╰──────────────────────────────────────────────────────────────────────────────╯
```

### 第 3 步（可选）：接入 MCP 工具，让 Gemini 直接读写本地代码与终端
详见下方 **[连接 MCP 工具（不锁定特定服务）](#mcp-setup)** —— 支持任意 Gemini 网页端自定义关联应用（推荐单机 `local-shell-mcp` + Tailscale Funnel / Cloudflare Tunnel）。

---

## 核心命令与快捷键速查

| 命令 / 快捷键 | 分类 | 功能说明 |
| --- | --- | --- |
| **`/clear`** / **`/cls`** | 会话 | 在网页端开启全新空白对话 / 仅清空终端屏幕（保留当前网页对话） |
| **`/compact`** / **`/context`** | 会话 | 压缩总结当前长会话并无缝滚存到新对话 / 查看上下文负载与滚存策略 |
| **`/resume`** / **`/history`** | 会话 | 列出网页端最近 25 条历史会话，支持序号或关键词切换续接 |
| **`/rewind`** / **`/checkpoint`** | 快照 | 非侵入 Git 安全快照管理（保存、查看、回滚） |
| **`/goal <目标>`** | 长任务 | 多轮自主长任务闭环（`--verify` 验收、`--max` 轮数上限、自动滚存、低配额暂停） |
| **`/plan <任务>`** / **`/review`** | 研发 | 只读规划方案（确认后 `/plan run` 执行）/ 一键审查当前 Git 未提交 Diff |
| **`/model`** / **`/think`** / **`/mode`** | 模型 | 切换网页模型、思考深度（高/中/低/自动）或 Chat ↔ Task 模式 |
| **`/permissions`** / **`Shift+Tab`** | 权限 | 循环切换工具权限模式：**`[只读]`** → **`[询问]`**（三选项审批）→ **`[自动]`** |
| **`/preview [路径]`** | 媒体 | 预览最近生成的图片/大文件卡片，或直接终端内预览指定本地图片/文档 |
| **`/mcp`** / **`/usage`** / **`/status`** | 监控 | 查看/重启 MCP 链路与切换 `smart`/`manual` 模式 / 同步官方配额 / 桥接诊断 |
| **`/web`** / **`/raw`** / **`/mcp <话>`** | 工具 | 原生 Google Search 联网引用 / 本轮跳过 `@MCP` / 本轮强制唤醒 `@MCP` |
| **`@file:<路径>`** / **`@img:<路径>`** / **`@git`** | 上下文 | 无需 MCP 即可注入本地源码、图片或当前 Git Diff（含空格路径加引号） |
| **`/ui`** / **`/browser`** / **`/reload`** | 窗口 | 唤起伴生控制小窗 / 显隐后台浏览器 / 一键热重载扩展（免开扩展管理页） |
| **`/theme`** / **`/lang`** / **`/copy`** | 体验 | 明暗双主题无损切换 / 切换中英文界面 / 复制回复或指定代码块 |
| **`Alt+S`** / **`/steer`** / **`/queue`** | 调度 | 生成期间立即插话改向 / 查看或清空待发送队列 |
| **`Ctrl+V`** / **`Alt+V`** / 右键 | 粘贴 | 剪贴板截图、文件、PDF 或长文本自动折叠为附件标签 |
| **`Ctrl+T`** / **`F2`** / 双击 **`Esc`** | 快捷键 | 打开多轮思考轨迹浮层 / 切换轨迹显示模式 / 确认打断当前任务 |

---

## 系统架构（全模块化 `<20 KB` 分层设计）

```mermaid
flowchart LR
    TUI["全屏真彩 TUI\n(bridge/tui/)\nprompt_toolkit + Rich"]
    UI["伴生小窗 (/ui)\n127.0.0.1:18765"]
    SRV["本地 FastAPI 桥接\n(bridge/srv/)\nREST + OpenAI /v1 + SSE"]
    SW["MV3 扩展后台\n(extension/src/background/)\nWS + 用量常驻页 + 后台下载"]
    DOM["页面引擎\n(extension/src/content/bridge/)\n原子粘贴 + 媒体直链 + 权限审批"]
    MCP["任意网页端 MCP 工具\n(如 local-shell-mcp / GitHub)"]

    TUI <-->|"SSE 流式事件\n(文本/思考/审批/图片/文件)"| SRV
    UI <-->|"REST + /ws/companion"| SRV
    SRV <-->|"/ws/extension"| SW
    SW <-->|"chrome.tabs / downloads"| DOM
    DOM <-->|"原生 @Chip 挂载 + 交互审批"| MCP
```

---

<a id="mcp-setup"></a>
## 连接 MCP 工具（不锁定特定服务）

本工具不绑定任何特定 MCP，只要能在 Gemini 网页端「自定义 → 关联应用」挂载的 MCP 均可直接使用：
- **随时热切换**：在 `/ui` 的 **MCP 自动前缀控制** 中修改 `App 名称` 与 `Chip 搜索词`，即时生效。
- **推荐 `smart` 模式**：新对话首轮自动挂载 `@Chip` 唤醒工具，后续轮次复用已热连链路不再重复刷屏；若检测到断连、401 未授权或芯片降级，自动提醒或尝试重连。

> [!IMPORTANT]
> **Connector 名称需与配置一致**：你在 Gemini 网页端填写的自定义关联应用名称（例如 `Local Shell Mcp`）必须与 `/ui` 中的 `App 名称` 及 `Chip 搜索词` 匹配，首轮 `@` 芯片才能准确命中。

**可选单机本地控制方案（外部独立部署）**：在独立目录部署 `local-shell-mcp`（仅监听 `127.0.0.1`，严格限定工作目录并启用 Bearer Token），搭配 **Tailscale Funnel**（永久固定域名）或 **Cloudflare Tunnel**（`cloudflared`）暴露单通道 HTTPS 供 Gemini 网页端接入，无需 VPS 或复杂组网。

---

## 本机 OpenAI `/v1` 接口与外部 Agent 接入

桥接服务同时暴露**纯本机回环（`127.0.0.1`）OpenAI 兼容接口**（不抓 Cookie、非逆向 RPC、严禁暴露到公网）：

| 参数 | 配置值 |
| --- | --- |
| **Base URL** | `http://127.0.0.1:18765/v1` |
| **API Key** | 项目根目录 `secrets.json` 中的 `bridge_token`（支持 `Bearer` 与 `x-goog-api-key`） |
| **Model** | `gemini-web`（或任意模型别名） |
| **支持能力** | `GET /v1/models`、`POST /v1/chat/completions`（流式 SSE、`reasoning_content`、多轮消息、Base64 图片） |

- **兼容工具**：Cline、Roo Code、Aider、Cherry Studio、Open WebUI、Continue 及任意 OpenAI SDK。
- **非交互管道模式（供外部 Agent / 脚本调用）**：
```powershell
Get-Content .\error.log | .\venv\Scripts\python.exe -m bridge.cli -p "定位报错根因并给出修复方案" --json
```
- **内置「第二大脑」Skill 模板**：仓库已附带 [`examples/skill/gemini-web-assistant/SKILL.md`](examples/skill/gemini-web-assistant/SKILL.md)，可复制到其他 Coding Agent 的 `skills/` 目录即插即用。

---

## 多账号隔离

每个 Google 账号拥有完全独立的 `profiles/<账号ID>/` 浏览器配置、Cookie、会话与用量账本：
- **图形化切换**：CLI 输入 `/ui` → 顶部「账号」栏新建并一键切换。
- **命令行切换**：`powershell -NoProfile -ExecutionPolicy Bypass -File '.\scripts\Switch-Profile.ps1' -Profile work -Label '工作号'`。

---

## 开源项目声明与致谢

本项目为基于上游 MIT 开源项目的深度二次开发版本，特此完整声明所使用的上游代码、可选外部工具及开源依赖：

### 1. 上游基础项目与衍生说明
- **[Krittof/gemini-web-bridge-cli](https://github.com/Krittof/gemini-web-bridge-cli)**（MIT License）
  - 本仓库基于上游 `v1.4.3` 基线演进，在保留本地桥接理念的同时，完成了全屏真彩 TUI 重构、终端内看图与大文件直链下载卡、三选项权限审批、智能 MCP 健康监控、会话指标持久化以及全仓 `<20 KB` 模块化拆分。
  - 已移植融合上游 `v1.4.4`（[PR #20](https://github.com/Krittof/gemini-web-bridge-cli/pull/20) by `@Healway` 及 `f324095`）中的后台侧边栏静默断连检测、长文本原子粘贴与提交确认防误判加固。
  - `extension/` 中的自动确认与桥接通信协议亦继承并扩展自上述上游项目。

### 2. 可选外部配套工具（独立部署，不含在本仓库源码中）
- **local-shell-mcp** — 可选本地 Shell / 文件 MCP 服务端，用户在独立目录运行并按需接入。
- **Tailscale Funnel** / **Cloudflare Tunnel (`cloudflared`)** — 可选 HTTPS 穿透工具，用于本地回环与 Gemini 网页端之间的安全连接。

### 3. 核心 Python 开源依赖（见 [requirements.txt](requirements.txt)）

| 开源项目 | 许可证 | 用途 |
| --- | --- | --- |
| [FastAPI](https://github.com/fastapi/fastapi) | MIT | 本地回环 REST / OpenAI `/v1` 桥接服务端 |
| [Uvicorn](https://github.com/encode/uvicorn) | BSD-3-Clause | ASGI HTTP 与 WebSocket 服务引擎 |
| [websockets](https://github.com/python-websockets/websockets) | BSD-3-Clause | 浏览器扩展与伴生小窗双向实时通信 |
| [HTTPX](https://github.com/encode/httpx) | BSD-3-Clause | CLI 流式 SSE 与本地 API 客户端 |
| [prompt_toolkit](https://github.com/prompt-toolkit/python-prompt-toolkit) | BSD-3-Clause | 全屏真彩 TUI 布局、快捷键与鼠标交互 |
| [Rich](https://github.com/Textualize/rich) | MIT | Markdown 表格、代码高亮与终端排版 |
| [python-multipart](https://github.com/Kludex/python-multipart) | Apache-2.0 | 媒体与文档表单上传解析 |
| [pytest](https://github.com/pytest-dev/pytest) | MIT | 单元测试、DOM 引擎测试与端到端回归验证 |

---

## 风险提示、隐私守卫与工程文档

> [!WARNING]
> **合理使用与风控提示**：本项目仅在本机 `127.0.0.1` 驱动你本人已登录的官方网页，不抓 Cookie、不走第三方中转；但浏览器自动化仍处于服务条款灰色地带，请勿高频并发轰炸或滥用无人值守任务。`/goal` 已内置轮间冷却、轮次上限与低配额自动暂停，请节制使用。本项目与 Google / Gemini 官方无任何关联。

- **隐私防泄漏**：`.gitignore` 与 `scripts/git-hooks/pre_commit_check.py` 强制拦截 `profiles/`、`secrets.json`、`config.json`、`extension/src/shared/bridge-bootstrap.js`、`logs/`、`media/`、`handoffs/`、`goals/`、`venv/` 与 `*.lnk`，防止本地凭据误提交。
- **工程文档**：[AGENTS.md](AGENTS.md)（模块地图与 Git 守卫规范） · [docs/DEPLOY_HANDOFF.md](docs/DEPLOY_HANDOFF.md)（本地 API 与运行规范）。
- **开源协议**：遵循 [MIT License](LICENSE)，详见许可证全文。
