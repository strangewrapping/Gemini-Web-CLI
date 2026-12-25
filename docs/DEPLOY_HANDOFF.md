# Gemini Web Bridge CLI — Deployment & Integration Handoff (Sanitized)

> Sanitized reference for external local callers (such as `agent-console`) and desktop maintenance. Contains **zero** tokens, cookies, emails, or credentials.

## 1. Runtime Layout

| Item | Value |
| --- | --- |
| Repository | `D:\Documents\gemini-web-bridge-cli` |
| Python venv | `D:\Documents\gemini-web-bridge-cli\venv\Scripts\python.exe` (Python 3.11) |
| Dedicated Browser | Google Chrome (`profiles\default`, isolated from daily Chrome) |
| Local Bridge API | `http://127.0.0.1:18765` (loopback only, never `0.0.0.0`) |
| OpenAI Base URL | `http://127.0.0.1:18765/v1` |
| Solo Desktop Wrapper | `D:\LSM-Standalone` (isolated `local-shell-mcp` + Tailscale Funnel HTTPS, outside this repo) |

## 2. Two Operating Modes

1. **External Read-Only API Mode (`agent-console`)**
   - Start background engine only:
     ```powershell
     powershell -NoProfile -ExecutionPolicy Bypass -File 'D:\Documents\gemini-web-bridge-cli\scripts\Start-Engine.ps1' -OffScreen
     ```
   - Read Bearer Token dynamically at runtime from `D:\Documents\gemini-web-bridge-cli\secrets.json` (`bridge_token`).
   - Always bypass system proxy (`trust_env=False` / `NO_PROXY=127.0.0.1,localhost`).
   - Pass `"x_ephemeral": true`, `"x_guarded_mcp": true`, `"x_mcp_prefix": "off"`, `"x_allow_local_attachments": false`, `"x_preferred_mode": "chat"` for isolated read-only reviews.
   - Enforce `max_concurrency = 1` (single global `turn_lock` on the server).
   - Never send a `model` ID containing `flash-lite` (short-circuited for auxiliary title calls).

2. **Standalone Desktop TUI Mode (`Gemini-Web-CLI.lnk`)**
   - Launches Windows Terminal profile `Gemini Web Bridge` with full-screen TUI (`bridge/tui/`), optional Companion UI (`/ui`), isolated Chrome, and standalone `D:\LSM-Standalone` MCP bridge with automatic teardown on CLI exit.
   - Stop all bridge + dedicated Chrome processes:
     ```powershell
     powershell -NoProfile -ExecutionPolicy Bypass -File 'D:\Documents\gemini-web-bridge-cli\scripts\Stop-All.ps1'
     ```

## 3. Verified Local Endpoints

| Endpoint | Auth | Notes |
| --- | --- | --- |
| `GET /api/health` | Loopback | `ok`, `extension_connected`, `busy`, `active_profile`, `uptime_s` |
| `GET /api/state` | Loopback | Full live snapshot (model, thinking, session, usage, config) |
| `GET /v1/models` | Bearer | OpenAI model list (`gemini-web`, etc.) |
| `POST /v1/chat/completions` | Bearer | Supports `stream: true/false`, `reasoning_content`, base64 `image_url`, `system` (<24 KB) |
| `POST /api/session/new` | Loopback | Open blank chat and reset session counters |
| `POST /api/turn/stop` | Loopback | Click Gemini Web Stop button and release `turn_lock` |
| `POST /api/shutdown` | Bearer | Graceful bridge shutdown |

## 4. Non-Interactive CLI Pipe Invocation

```powershell
& 'D:\Documents\gemini-web-bridge-cli\venv\Scripts\python.exe' -m bridge.cli -p "Summarize key changes" --json
```
Returns `{"ok": true, "answer": "...", "thoughts": "..."}`.

## 5. Known Boundaries

- Native OpenAI JSON `tools` / `tool_calls` are stripped on `/v1/chat/completions`; MCP tools operate natively on the Gemini Web side via Connectors.
- Long threads on `gemini.google.com/app` can occasionally hit Google's conversation-level safety refusal; use `/clear` to reset into a clean thread.
- Never commit `secrets.json`, `config.json`, `profiles/`, `logs/`, or `extension/src/shared/bridge-bootstrap.js`.
