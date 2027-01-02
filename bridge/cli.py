"""Standalone CLI entry point, non-interactive -p/--json runner, and bridge process helpers."""

from __future__ import annotations

import argparse
import atexit
import ctypes
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import httpx
from rich.console import Console

PROJECT_ROOT = Path(os.environ.get("GEMINI_BRIDGE_ROOT", Path(__file__).resolve().parent.parent)).resolve()
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if __name__ == "__main__":
    sys.modules.setdefault("bridge.cli", sys.modules[__name__])

from bridge.cli_banner import (
    _parse_posix_trace_key,
    _render_emblem_lines,
    print_banner,
    print_full_trace,
    print_help,
    render_resumed_session_card,
    show_trace_overlay,
)
from bridge.cli_classic import build_bottom_toolbar, run_classic_tui, stream_rich
from bridge.cli_completer import (
    MENTION_COMPLETIONS,
    SLASH_INLINE_HINTS,
    SLASH_SUBCOMMANDS,
    SlashCompleter,
    get_slash_commands,
)
from bridge.cli_markdown import (
    _StreamRenderer,
    _format_inline_spans,
    _highlight_code_line,
    _highlight_code_raw,
    _inline_md_to_rich_text,
    _is_table_candidate_line,
    _is_table_separator_line,
    _normalize_cell_markdown,
    _parse_table_alignments,
    _render_answer_lines_ansi,
    _render_markdown_table_ansi,
    _split_table_row,
    _style_inline_markdown,
    _typewriter_ansi,
)
from bridge.cli_theme import (
    THEME_PALETTES,
    _ANSI_STRIP_RE,
    _read_solo_lsm_badge,
    _truncate_for_cols,
    _visual_rows_for_line,
    apply_terminal_osc_theme,
    format_model_display,
    get_ui_theme,
    set_ui_theme,
    sync_wt_profile_scheme,
    theme_colors,
)
from bridge.features import APP_VERSION, expand_prompt_mentions
from bridge.i18n import t
from bridge.srv.lease import _is_lease_pid_alive, get_current_process_creation_time_100ns

CONFIG_PATH = PROJECT_ROOT / "config.json"
SECRETS_PATH = PROJECT_ROOT / "secrets.json"
HISTORY_PATH = PROJECT_ROOT / "logs" / ".cli_history"
_INITIAL_CLI_SESSIONS_PATH = PROJECT_ROOT / "logs" / "cli_sessions.json"
CLI_SESSIONS_PATH = _INITIAL_CLI_SESSIONS_PATH


def _resolve_cli_sessions_path(sessions_path: Optional[Path] = None) -> Path:
    if sessions_path is not None:
        return sessions_path
    if CLI_SESSIONS_PATH != _INITIAL_CLI_SESSIONS_PATH:
        return CLI_SESSIONS_PATH
    return PROJECT_ROOT / "logs" / "cli_sessions.json"

if os.name == "nt":
    os.system("")

_SHUTDOWN_DONE = False
_CTRL_HANDLER_REF = None


def load_connection() -> Tuple[str, str]:
    host, port = "127.0.0.1", 18765
    if CONFIG_PATH.exists():
        try:
            cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            host = str(cfg.get("host") or host)
            port = int(cfg.get("port") or port)
        except Exception:
            pass
    token = ""
    if SECRETS_PATH.exists():
        try:
            sec = json.loads(SECRETS_PATH.read_text(encoding="utf-8"))
            token = str(sec.get("bridge_token") or "")
        except Exception:
            pass
    return f"http://{host}:{port}", token


def fetch_state(client: httpx.Client, base_url: str) -> Optional[Dict[str, Any]]:
    try:
        r = client.get(f"{base_url}/api/state", timeout=1.2)
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return None


def stream_plain(client: httpx.Client, base_url: str, token: str, prompt: str, *, json_output: bool = False) -> int:
    """Plain stdout streaming (or structured --json) for non-interactive -p mode."""
    expanded = expand_prompt_mentions(prompt, Path.cwd())
    url = f"{base_url}/v1beta/models/gemini-web:streamGenerateContent?alt=sse"
    headers = {"x-goog-api-key": token, "Content-Type": "application/json"}
    payload = {"contents": [{"role": "user", "parts": [{"text": expanded.prompt}]}]}
    answer_chunks: list[str] = []
    thought_chunks: list[str] = []
    bridge_error: Optional[Dict[str, Any]] = None
    try:
        with client.stream("POST", url, headers=headers, json=payload, timeout=None) as resp:
            if resp.status_code != 200:
                err_txt = resp.read().decode("utf-8", errors="replace")
                if json_output:
                    print(json.dumps({"ok": False, "status": resp.status_code, "error": err_txt}, ensure_ascii=False))
                else:
                    print(f"HTTP {resp.status_code}: {err_txt}", file=sys.stderr)
                return 1
            for line in resp.iter_lines():
                if not line or not line.startswith("data: "):
                    continue
                try:
                    frame = json.loads(line[6:])
                except Exception:
                    continue
                if isinstance(frame.get("bridgeError"), dict):
                    bridge_error = frame["bridgeError"]
                for cand in frame.get("candidates") or []:
                    for part in (cand.get("content") or {}).get("parts") or []:
                        txt = part.get("text")
                        if not txt:
                            continue
                        if part.get("thought"):
                            thought_chunks.append(txt)
                        else:
                            answer_chunks.append(txt)
                            if not json_output:
                                sys.stdout.write(txt)
                                sys.stdout.flush()
        full_answer = "".join(answer_chunks)
        if bridge_error is not None:
            if json_output:
                print(
                    json.dumps(
                        {
                            "ok": False,
                            "error": str(bridge_error.get("error") or bridge_error.get("code") or "bridge_error"),
                            "code": str(bridge_error.get("code") or "bridge_error"),
                            "answer": full_answer,
                            "thoughts": "".join(thought_chunks),
                        },
                        ensure_ascii=False,
                    )
                )
            else:
                print()
            return 1
        if json_output:
            print(json.dumps({"ok": True, "answer": full_answer, "thoughts": "".join(thought_chunks)}, ensure_ascii=False))
        else:
            print()
        return 0
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        if json_output:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        else:
            print(f"Bridge connection error: {exc}", file=sys.stderr)
        return 1


def _load_live_cli_sessions(sessions_path: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    path = _resolve_cli_sessions_path(sessions_path)
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(raw, dict):
        return {}
    live: Dict[str, Dict[str, Any]] = {}
    for k, entry in raw.items():
        if not isinstance(entry, dict):
            continue
        try:
            ep = int(entry.get("pid") or k)
        except Exception:
            continue
        if ep > 0 and _is_lease_pid_alive(ep, entry.get("creation_time_100ns")):
            live[str(ep)] = {"pid": ep, "creation_time_100ns": entry.get("creation_time_100ns"), "started_at": entry.get("started_at")}
    return live


def _save_cli_sessions(sessions: Dict[str, Dict[str, Any]], sessions_path: Optional[Path] = None) -> None:
    path = _resolve_cli_sessions_path(sessions_path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if sessions:
            path.write_text(json.dumps(sessions, ensure_ascii=False), encoding="utf-8")
        elif path.exists():
            path.unlink()
    except Exception:
        pass


def register_cli_session(pid: Optional[int] = None, creation_time_100ns: Optional[int] = None, *, sessions_path: Optional[Path] = None) -> None:
    my_pid = int(os.getpid() if pid is None else pid)
    ctime = get_current_process_creation_time_100ns() if (pid is None and creation_time_100ns is None) else creation_time_100ns
    sessions = _load_live_cli_sessions(sessions_path)
    sessions[str(my_pid)] = {"pid": my_pid, "creation_time_100ns": ctime, "started_at": time.time()}
    _save_cli_sessions(sessions, sessions_path)


def unregister_cli_session_and_has_others(pid: Optional[int] = None, *, sessions_path: Optional[Path] = None) -> bool:
    my_pid = int(os.getpid() if pid is None else pid)
    sessions = _load_live_cli_sessions(sessions_path)
    sessions.pop(str(my_pid), None)
    _save_cli_sessions(sessions, sessions_path)
    return bool(sessions)


def shutdown_all_processes() -> None:
    """Stop bridge daemon and dedicated Gemini browser processes when the LAST CLI exits."""
    global _SHUTDOWN_DONE
    if _SHUTDOWN_DONE:
        return
    _SHUTDOWN_DONE = True
    if unregister_cli_session_and_has_others():
        return
    if sys.platform == "darwin":
        stop_script = PROJECT_ROOT / "scripts" / "mac" / "stop-all.sh"
        if stop_script.exists():
            try:
                subprocess.run(["bash", str(stop_script)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=6)
            except Exception:
                pass
        return
    if sys.platform.startswith("linux"):
        stop_script = PROJECT_ROOT / "scripts" / "linux" / "stop-all.sh"
        if stop_script.exists():
            try:
                subprocess.run(["bash", str(stop_script)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=6)
            except Exception:
                pass
        return
    stop_script = PROJECT_ROOT / "scripts" / "Stop-All.ps1"
    if not stop_script.exists():
        return
    try:
        kwargs: Dict[str, Any] = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "timeout": 6}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        exclude_pids = f"{os.getpid()},{os.getppid()}"
        subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(stop_script), "-ExcludePids", exclude_pids],
            **kwargs,
        )
    except Exception:
        pass


def install_close_hook() -> None:
    global _CTRL_HANDLER_REF
    register_cli_session()
    atexit.register(shutdown_all_processes)
    if os.name == "nt":
        try:
            handler_t = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_uint)

            def _handler(ctrl_type: int) -> bool:
                if ctrl_type in (2, 5, 6):
                    shutdown_all_processes()
                return False

            _CTRL_HANDLER_REF = handler_t(_handler)
            ctypes.windll.kernel32.SetConsoleCtrlHandler(_CTRL_HANDLER_REF, True)
        except Exception:
            pass
        return
    for sig_name in ("SIGHUP", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, lambda _s, _f: (shutdown_all_processes(), sys.exit(0)))
            except Exception:
                pass


install_windows_close_hook = install_close_hook


def launch_companion_ui(console: Console, base_url: Optional[str] = None) -> None:
    resolved_url = base_url or load_connection()[0]
    if sys.platform == "darwin":
        script = PROJECT_ROOT / "scripts" / "mac" / "open-companion.sh"
        cmd = ["bash", str(script)] if script.exists() else ["open", resolved_url]
        try:
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            console.print(t("cli.ui.opened", url=resolved_url))
        except Exception as exc:
            console.print(t("cli.ui.failed", exc=exc))
        return
    if sys.platform.startswith("linux") or os.name != "nt":
        script = PROJECT_ROOT / "scripts" / "linux" / "open-companion.sh"
        cmd = ["bash", str(script)] if (sys.platform.startswith("linux") and script.exists()) else ["xdg-open", resolved_url]
        try:
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            console.print(t("cli.ui.opened", url=resolved_url))
        except Exception as exc:
            console.print(t("cli.ui.failed_manual", exc=exc, url=resolved_url))
        return
    script = PROJECT_ROOT / "scripts" / "Open-Companion.ps1"
    if not script.exists():
        console.print(t("cli.ui.missing_ps1"))
        return
    try:
        subprocess.Popen(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        console.print(t("cli.ui.opened", url=resolved_url))
    except Exception as exc:
        console.print(t("cli.ui.failed", exc=exc))


def relaunch_browser_window(console: Console, client: httpx.Client, base_url: str) -> None:
    if os.name == "nt":
        script = PROJECT_ROOT / "scripts" / "Start-Engine.ps1"
        if not script.exists():
            console.print(f"[#ef4444]Missing {script}[/]")
            return
        cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)]
        kwargs: Dict[str, Any] = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    else:
        sub = "mac" if sys.platform == "darwin" else "linux"
        cmd = ["bash", str(PROJECT_ROOT / "scripts" / sub / "start-engine.sh")]
        kwargs = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "start_new_session": True}

    console.print("[#60a5fa]正在重新拉起独立 Gemini 浏览器窗口并等待扩展重连...[/]")
    try:
        subprocess.Popen(cmd, cwd=str(PROJECT_ROOT), **kwargs)
    except Exception as exc:
        console.print(f"[#ef4444]重启浏览器失败: {exc}[/]")
        return
    for _ in range(24):
        time.sleep(0.5)
        st = fetch_state(client, base_url)
        if st and st.get("extension_connected"):
            console.print("[#22c55e]已重新启动独立 Gemini 浏览器窗口，扩展已重新连接！(需要隐藏时请输入 /browser hide)[/]")
            return
    console.print("[#eab308]浏览器已拉起，但扩展暂未上报连接。请确认页面已加载 https://gemini.google.com/app 后再试 /status。[/]")


def toggle_browser_window(console: Console, client: httpx.Client, base_url: str, action: str = "toggle") -> None:
    if action in {"start", "open", "relaunch", "restart"}:
        relaunch_browser_window(console, client, base_url)
        return
    try:
        r = client.post(f"{base_url}/api/browser/visibility", json={"action": action}, timeout=12.0)
        data = r.json() if r.status_code == 200 else {}
        if data.get("ok"):
            console.print(t("cli.browser.hidden") if data.get("hidden") is True else t("cli.browser.shown"))
        elif action in {"show", "toggle"}:
            console.print("[#eab308]未检测到运行中的独立浏览器窗口，自动为你重新拉起...[/]")
            relaunch_browser_window(console, client, base_url)
        else:
            err = str(data.get("error") or "").strip()
            console.print(f"[#eab308]{err}[/]" if err else t("cli.browser.not_found"))
    except Exception as exc:
        console.print(t("cli.browser.failed", exc=exc))


def _is_shift_pressed_win32() -> bool:
    if sys.platform != "win32":
        return False
    try:
        return bool(ctypes.windll.user32.GetAsyncKeyState(0x10) & 0x8000)
    except Exception:
        return False


def run_tui(client: httpx.Client, base_url: str, token: str) -> int:
    return run_classic_tui(sys.modules[__name__], client, base_url, token)


def _resolve_non_interactive_prompt(prompt_arg: Optional[str], stdin_is_tty: bool, stdin_text: str) -> Optional[str]:
    piped = stdin_text.strip() if not stdin_is_tty else ""
    if prompt_arg is None:
        return piped or None
    if prompt_arg == "-":
        return piped
    return f"{prompt_arg}\n\n---\n[Piped Stdin]\n{piped}" if piped else prompt_arg


def send_callback(
    client: httpx.Client,
    base_url: str,
    token: str,
    target: str,
    prompt: str,
    *,
    caller: str = "",
    caller_prefix: str = "CLI",
    wait_lock: float = 30.0,
    restore_chat: bool = False,
    apply_prefix: bool = False,
    json_output: bool = False,
) -> int:
    payload = {
        "target": target, "message": prompt, "caller": caller, "caller_prefix": caller_prefix,
        "wait_lock_sec": wait_lock, "restore_url": restore_chat, "apply_prefix": apply_prefix,
    }
    try:
        r = client.post(f"{base_url}/api/callback", headers={"x-goog-api-key": token}, json=payload, timeout=max(120.0, wait_lock + 620.0))
    except Exception as exc:
        if json_output:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        else:
            print(f"Callback request failed: {exc}", file=sys.stderr)
        return 1
    data: dict = {"ok": False, "error": r.text}
    if r.headers.get("content-type", "").startswith("application/json"):
        try:
            parsed = r.json()
            if isinstance(parsed, dict):
                data = parsed
        except Exception:
            pass
    if json_output:
        print(json.dumps(data, ensure_ascii=False))
    elif r.status_code == 200 and data.get("ok"):
        print(data.get("reply") or "")
    else:
        print(f"Callback failed (HTTP {r.status_code}): {data.get('error') or data}", file=sys.stderr)
    return 4 if r.status_code == 409 else (0 if (r.status_code == 200 and data.get("ok")) else 1)


def main() -> int:
    parser = argparse.ArgumentParser(description="Standalone Open-Source TUI CLI for Gemini Web Local Bridge")
    parser.add_argument("-p", "--print", dest="prompt", nargs="?", const="-", default=None, help="Run a single prompt non-interactively")
    parser.add_argument("--json", dest="json_output", action="store_true", help="Emit structured JSON output in -p mode")
    parser.add_argument("--target", "--chat", dest="target", default="", help="Target conversation URL, ID, or title")
    parser.add_argument("--caller", default="", help="Caller tag prepended to callback messages")
    parser.add_argument("--caller-prefix", dest="caller_prefix", default="CLI", help="Optional prefix before caller tag")
    parser.add_argument("--wait-lock", dest="wait_lock", type=float, default=30.0, help="Seconds to wait for anti-collision lock")
    parser.add_argument("--restore-chat", dest="restore_chat", action="store_true", help="Restore previous conversation URL after callback")
    parser.add_argument("--with-mcp-prefix", dest="with_mcp_prefix", action="store_true", help="Keep @MCP prefix during callback")
    parser.add_argument("--classic", dest="classic_tui", action="store_true", help="Use classic readline PromptSession TUI")
    args = parser.parse_args()

    base_url, token = load_connection()
    if not token:
        print(f"Missing bridge_token in {SECRETS_PATH}. Start the bridge first.", file=sys.stderr)
        return 1

    stdin_is_tty = sys.stdin.isatty()
    non_interactive_prompt = _resolve_non_interactive_prompt(args.prompt, stdin_is_tty, "" if stdin_is_tty else sys.stdin.read())
    with httpx.Client(trust_env=False) as client:
        if non_interactive_prompt is not None:
            if args.target:
                return send_callback(
                    client, base_url, token, args.target, non_interactive_prompt,
                    caller=args.caller, caller_prefix=args.caller_prefix, wait_lock=args.wait_lock,
                    restore_chat=args.restore_chat, apply_prefix=args.with_mcp_prefix, json_output=args.json_output,
                )
            return stream_plain(client, base_url, token, non_interactive_prompt, json_output=args.json_output)
        if not args.classic_tui:
            try:
                from bridge.tui.app import run_fullscreen_tui
                rc, wants_classic = run_fullscreen_tui(sys.modules[__name__], client, base_url, token)
                if not wants_classic:
                    return rc
            except Exception as exc:
                print(f"[TUI] Falling back to classic mode: {exc}", file=sys.stderr)
        return run_tui(client, base_url, token)


if __name__ == "__main__":
    raise SystemExit(main())
