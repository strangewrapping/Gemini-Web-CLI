# Gemini Web Bridge CLI — 开发与协作规范

本地回环桥接器（`127.0.0.1:18765`）：通过 Chrome MV3 扩展将已登录的 Gemini 网页端（`gemini.google.com/app`）接入全屏 Python TUI、伴生控制小窗（`/ui`）与本地 OpenAI `/v1/*` 兼容接口。

## 模块架构地图

- `bridge/cli.py` 与 `bridge/cli_*.py` — CLI 入口（`cli`）、主题（`cli_theme`）、命令补全（`cli_completer`）、Markdown/表格渲染（`cli_markdown`）、启动横幅（`cli_banner`）、经典回退模式（`cli_classic`）
- `bridge/tui/` — 全屏 `prompt_toolkit` 终端界面（`app`、`session`、`bars`、`clipboard`、`code_cards`、`image_render`、`media_cards`、`commands`、`keybindings`、`poller`、`retheme`、`selection`、`stream_worker`、`turn_ui`、`transcript`）
- `bridge/server.py` 与 `bridge/srv/` — FastAPI 桥接入口与子模块（`config_helpers`、`formatters`、`state`、`session_store`、`mcp_health`、`lease`、`handoff`、`turn_engine`、`slash_handlers`、`stream_core`、`stream_guarded`、`routes_llm`、`routes_api`、`routes_session`、`routes_media`、`ws_extension`、`ws_sync`、`browser_vis`、`companion_pin`）
- `bridge/features/` — 扩展斜杠功能模块（`/cd`、`/mcp`、`/plan`、`/goal`、`/review`、`/rewind`、`/reload`、`callback`）
- `bridge/protocols/openai_chat.py` — 本地 OpenAI `/v1/chat/completions` 与 `/v1/models` 协议适配器
- `bridge/static/` — 伴生控制小窗前端（`/ui`）
- `extension/src/` — MV3 后台服务（`background/bridge-ws*.js`）与模块化网页 DOM 引擎（`content/bridge/dom-*.js` + `content/bridge-dom.js`）
- `docs/` — 部署与接口交接文档（见 `docs/DEPLOY_HANDOFF.md`）

## 工程与 Git 规则

- 提交被钩子拦截时，按报错拆细模块后再提交（源码与测试单文件上限 `20,000` 字节，见 `scripts/git-hooks/pre_commit_check.py`）。
- 新增函数或规则前先检索仓库是否已有同类实现；同一条业务规则只保留唯一出处。
- 所有重构与修复在独立分支按小步提交（Conventional Commits：`feat:` / `fix:` / `refactor:` / `chore:`），合并前必须通过：
  ```powershell
  & '.\venv\Scripts\python.exe' -m py_compile bridge\cli.py bridge\server.py bridge\tui_app.py
  $env:PYTHONUTF8 = '1'; & '.\venv\Scripts\pytest.exe' -q
  ```
- **零凭据泄漏红线**：严禁提交、读取或打印 `secrets.json`、`config.json`、`profiles/`、`logs/`、`extension/src/shared/bridge-bootstrap.js` 及外部 `D:\LSM-Standalone\secrets.json`。
- **目录边界**：未经明确授权，不修改 `D:\LSM-Standalone` 或其他外部业务仓库。

## 平台与架构避坑记录

- **Windows PowerShell 5.1**：禁止使用 `&&`、`||`、`??`；含 `!` 的路径必须用单引号；`.ps1` 脚本保持纯 ASCII。
- **Windows 子进程管道死锁**：调用会拉起后台常驻进程（如 `local-shell-mcp.exe`）的 PowerShell 脚本时，禁止用 `subprocess.run(..., capture_output=True)` 匿名管道，必须改用临时文件重定向 + `Popen(..., close_fds=True).wait()`。
- **`prompt_toolkit` 闪烁防治**：`DynamicStyle` 必须按主题缓存 `PTStyle` 实例；后台轮询状态无变化时不触发 `invalidate()`；鼠标模式仅用 `\x1b[?1002h`（拖拽），禁用 `\x1b[?1003h`（悬停）。
- **`prompt_toolkit` 鼠标与宽字符**：空行必须补 `[("", " ")]` 避免点击退化到 `(0, 0)`；卡片按钮坐标按显示列宽（`get_cwidth`）计算，避免用显示宽度不稳定的彩色 Emoji 做边界对齐；状态图标 `⚙`、`⚠`、`⚡` 后保留双空格。
- **后台隐藏 Chrome DOM 识别**：离屏/隐藏窗口元素 `getBoundingClientRect()` 为 `0x0`，须用 `isCssVisible` 检测可见性并在全文档范围扫描权限卡片；改扩展后用 `/reload` 或扩展页刷新生效。
- **Pytest 临时目录**：`pytest.ini` 固定 `--basetemp=.pytest_tmp`，规避 Windows 下 `D:\Temp` 的 `WinError 5`。
