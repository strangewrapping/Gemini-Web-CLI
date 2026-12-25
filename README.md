# Gemini Web CLI

Local loopback bridge (`127.0.0.1:18765`) turning a signed-in **Gemini Web** session (`https://gemini.google.com/app`) into a full-screen terminal CLI, Companion Web UI (`/ui`), and local OpenAI-compatible `/v1` API — with zero cookie scraping and zero per-token API billing.

## Highlights

- **Full-screen TUI (`bridge/tui/`)**: Dark Neon Pixel & Light Riso Paper themes (live `/theme` retheming), framed collapsible syntax-highlighted code cards (`❏` copy + 5-line collapse), CJK-exact drag selection, full-width prompt highlighter bars, clipboard image/PDF/file staging chips (`Alt+V` / right-click), Queue (`Enter` while busy) & Steer preemption (`Alt+S` / `/steer`), and terminal `[询问]` tool approval (`y`/`a`/`n`).
- **Companion Control Panel (`/ui`)**: Neo-Brutalist bilingual (`中文`/`EN`) mini-window for model/thinking/mode switching, official quota monitoring, auto-handoff threshold slider, and File Staging tray.
- **Local Loopback OpenAI API (`/v1`)**: `GET /v1/models` and `POST /v1/chat/completions` (`stream`, `reasoning_content`, base64 vision, `x_ephemeral`, `x_guarded_mcp`) for local tools like `agent-console`, Cline, or Aider.
- **Non-Interactive Pipe Mode**: `python -m bridge.cli -p "..." --json` for scripts and agent harnesses.

## Quick Start (Windows PowerShell 5.1)

```powershell
# Install local venv & Desktop shortcut
powershell -NoProfile -ExecutionPolicy Bypass -File '.\Install.ps1' -CreateDesktopShortcut

# Enable Git pre-commit guardrails (blocks secrets & >20 KB source files)
powershell -NoProfile -ExecutionPolicy Bypass -File '.\scripts\Install-GitHooks.ps1'

# Run tests
$env:PYTHONUTF8 = '1'; & '.\venv\Scripts\pytest.exe' -q
```

## Core Commands & Hotkeys

| Command / Key | Action |
| --- | --- |
| `/clear` / `/cls` | Start a new blank web chat / Clear terminal screen only |
| `/compact` / `/context` | Compress & hand off session / Inspect context usage |
| `/resume` / `/rewind` | Switch recent web chats / Git checkpoint snapshot & restore |
| `/model` / `/think` / `/mode` | Switch active Gemini model, thinking depth, or Chat/Task mode |
| `/permissions` / `Shift+Tab` | Cycle `readonly` → `ask` → `auto` |
| `/mcp` / `/usage` / `/status` | MCP status / Sync official quota / Bridge diagnostics |
| `/ui` / `/browser` / `/reload` | Open Companion UI / Toggle hidden Chrome / Hot-reload extension |
| `/theme` / `/lang` / `/copy` | Switch Light/Dark / `zh`/`en` / Copy reply or code block |
| `Alt+S` / `/steer` / `/queue` | Preempt current turn & steer / Manage queued follow-ups |
| `Alt+V` / Right-click | Paste screenshot, PDF/file, or folded long text as chip |
| `Ctrl+T` / `F2` / `2×Esc` | Thinking trajectory overlay / Cycle trace mode / Double-tap abort |

## Documentation & Contributor Rules

- [AGENTS.md](AGENTS.md) — Architecture map, Git pre-commit guardrails, and platform pitfalls
- [docs/DEPLOY_HANDOFF.md](docs/DEPLOY_HANDOFF.md) — Local API integration and runtime boundaries

## Privacy & Security

`.gitignore` and `scripts/git-hooks/pre_commit_check.py` strictly block committing `profiles/`, `secrets.json`, `config.json`, `extension/src/shared/bridge-bootstrap.js`, `logs/`, `media/`, `handoffs/`, and `goals/`.

## License

MIT License (see [LICENSE](LICENSE)).
