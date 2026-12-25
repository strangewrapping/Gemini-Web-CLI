# Gemini Web Bridge CLI — Agent & Contributor Guide

Local loopback bridge (`127.0.0.1:18765`) connecting Gemini Web (`gemini.google.com/app`) via an MV3 Chrome extension to a full-screen Python TUI, Companion Web UI, and OpenAI-compatible `/v1/*` API.

## Architecture Map

- `bridge/cli.py` + `bridge/cli_*.py` — CLI entry (`cli`), theme (`cli_theme`), completer (`cli_completer`), Markdown/tables (`cli_markdown`), banner (`cli_banner`), classic fallback (`cli_classic`)
- `bridge/tui/` — Full-screen `prompt_toolkit` TUI (`app`, `session`, `bars`, `clipboard`, `code_cards`, `commands`, `keybindings`, `poller`, `retheme`, `selection`, `stream_worker`, `turn_ui`, `transcript`)
- `bridge/server.py` + `bridge/srv/` — FastAPI bridge facade & submodules (`config_helpers`, `formatters`, `state`, `lease`, `handoff`, `turn_engine`, `slash_handlers`, `stream_core`, `stream_guarded`, `routes_llm`, `routes_api`, `routes_session`, `routes_media`, `ws_extension`, `ws_sync`, `browser_vis`)
- `bridge/features/` — Modular slash commands (`/cd`, `/plan`, `/goal`, `/review`, `/rewind`, `/update`)
- `bridge/protocols/openai_chat.py` — Local OpenAI `/v1/chat/completions` & `/v1/models` adapter
- `bridge/static/` — Neo-Brutalist Companion Web UI (`/ui`)
- `extension/src/` — MV3 service worker (`background/bridge-ws*.js`) & modular Gemini Web DOM engine (`content/bridge/dom-*.js` + `content/bridge-dom.js`)
- `docs/` — Deployment handoff & architecture notes (see `docs/DEPLOY_HANDOFF.md`)

## Engineering & Git Rules

- 提交被钩子拒了，照报错拆文件再提交（源码单文件上限 20 KB / ~5,000 token，见 `scripts/git-hooks/pre_commit_check.py`）。
- 写新函数、新规则前，先搜项目里有没有现成的；同一条业务规则只保留唯一出处。
- 所有重构与修复在独立分支按小步提交（Conventional Commits：`refactor:` / `fix:` / `chore:`），合并前必须通过：
  ```powershell
  & '.\venv\Scripts\python.exe' -m py_compile bridge\cli.py bridge\server.py bridge\tui_app.py
  $env:PYTHONUTF8 = '1'; & '.\venv\Scripts\pytest.exe' -q
  ```
- **Zero secret leaks**: NEVER commit or log `secrets.json`, `config.json`, `profiles/`, `logs/`, `extension/src/shared/bridge-bootstrap.js`, or external `D:\LSM-Standalone\secrets.json`.
- **Scope boundary**: Keep `D:\LSM-Standalone` and external user repos untouched unless explicitly requested.

## Project-Specific Pitfalls

- **Windows PowerShell 5.1**: Never use `&&`, `||`, or `??`; single-quote paths containing `!`; keep `.ps1` scripts pure ASCII.
- **`prompt_toolkit` flicker**: Cache `PTStyle` instances per theme in `DynamicStyle` (fresh objects change `invalidation_hash()` and force full-screen repaints); never invalidate on unchanged poll state; use `\x1b[?1002h` (drag), never `\x1b[?1003h` (hover).
- **`prompt_toolkit` mouse selection**: `Window.mouse_handler()` reports **character index (`col`)**, not cell width, and falls back to `Point(0, 0)` on 0-char lines—always pad empty rows with `[("", " ")]`.
- **Windows Terminal emoji width**: Wide emoji (`⚙`, `⚠`, `⚡`) need two trailing spaces (`⚙  `) because Segoe UI Emoji draws ~2 cells while `wcwidth` reports 1.
- **Hidden Chrome DOM detection**: Off-screen Chrome returns `0x0` bounding rects; check CSS visibility (`isCssVisible`) and `document`-wide confirmation card selectors, then reload extension via `/reload`.
- **Pytest temp dir**: `pytest.ini` pins `--basetemp=.pytest_tmp` to avoid Windows `WinError 5` on `D:\Temp`.
