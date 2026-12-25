"""Optional --classic readline PromptSession TUI fallback (isolated from main CLI)."""

from __future__ import annotations

import codecs
import json
import shutil
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import httpx
from prompt_toolkit import PromptSession
from prompt_toolkit.application import run_in_terminal
from prompt_toolkit.formatted_text import HTML
from prompt_toolkit.history import FileHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.styles import Style as PTStyle
from rich.console import Console
from rich.rule import Rule

from bridge.features import APP_VERSION, FeatureRouter, start_background_update_check
from bridge.i18n import available_languages, get_language, set_language, t

from .cli_banner import print_banner, print_full_trace, print_help, show_trace_overlay
from .cli_completer import SLASH_SUBCOMMANDS, SlashCompleter, get_slash_commands
from .cli_markdown import _StreamRenderer
from .cli_theme import _read_solo_lsm_badge, _truncate_for_cols


def build_bottom_toolbar(state_cache: Dict[str, Any], client: httpx.Client, base_url: str, *, fetch_state_fn) -> HTML:
    now = time.monotonic()
    if now - state_cache.get("ts", 0.0) >= 1.5:
        state_cache["data"] = fetch_state_fn(client, base_url)
        state_cache["ts"] = now

    cols = max(40, shutil.get_terminal_size((100, 30)).columns)
    rule_line = f"<style fg='#3f4654'>{'─' * cols}</style>\n"
    st = state_cache.get("data")
    if not st or not st.get("ok"):
        return HTML(rule_line + " " + t("cli.status.offline_html"))

    ext = st.get("extension") or {}
    sess = st.get("session") or {}
    off = (st.get("usage") or {}).get("official") or {}
    chunks = []
    if not st.get("extension_connected"):
        chunks.append(f"<style fg='#f87171'>● {t('cli.status.ext_disconnected').lstrip('● ')}</style>")
    elif sess.get("busy"):
        chunks.append(f"<style fg='#fbbf24'>● {t('cli.status.generating').lstrip('● ')}</style>")
    else:
        chunks.append(f"<style fg='#4ade80'>●</style> <style fg='#cbd5e1'>{t('cli.status.connected').lstrip('● ')}</style>")

    model = ext.get("active_model") or "Web"
    think = f" · {ext['thinking_level']}" if ext.get("thinking_level") else ""
    mode = ext.get("chat_mode") or str(((st or {}).get("config") or {}).get("gemini_mode") or "chat").title()
    chunks.append(f"<style fg='#c4b5fd'><b>{model}</b></style><style fg='#94a3b8'>{think} · {mode}</style>")

    turns = int(sess.get("turn_count") or 0)
    hard_tok = max(1, int(sess.get("hard_warn_tokens") or 250000))
    ctx_pct = min(100, round(int(sess.get("est_total_tokens") or 0) / hard_tok * 100))
    ctx_col = "#f87171" if ctx_pct >= 85 else ("#fbbf24" if ctx_pct >= 50 else "#7dd3fc")
    chunks.append(f"<style fg='{ctx_col}'>{t('cli.status.context', turns=turns, pct=ctx_pct)}</style>")

    cur_pct = off.get("currentPct")
    if isinstance(cur_pct, (int, float)):
        cur_rem = max(0, int(100 - cur_pct))
        c_col = "#f87171" if cur_rem <= 15 else ("#fbbf24" if cur_rem <= 40 else "#4ade80")
        chunks.append(f"<style fg='{c_col}'>{t('cli.status.quota_cur', pct=cur_rem)}</style>")

    lsm_badge = _read_solo_lsm_badge()
    if lsm_badge:
        chunks.append(f"<style fg='#38bdf8'>{lsm_badge}</style>")
    return HTML(rule_line + "  " + "  <style fg='#475569'>·</style>  ".join(chunks) + "   <style fg='#64748b'>(/help)</style>")


def stream_rich(
    console: Console,
    client: httpx.Client,
    base_url: str,
    token: str,
    prompt: str,
    *,
    trace_mode: str = "collapsed",
    last_trace_store: Optional[Dict[str, Any]] = None,
) -> int:
    url = f"{base_url}/v1beta/models/gemini-web:streamGenerateContent?alt=sse"
    headers = {"x-goog-api-key": token, "Content-Type": "application/json"}
    payload = {"contents": [{"role": "user", "parts": [{"text": prompt}]}]}

    expand_thoughts = trace_mode == "expanded"
    hide_thoughts = trace_mode == "hidden"
    renderer = _StreamRenderer(expand_thoughts=expand_thoughts)
    answer_chunks: list[str] = []
    has_answer = False
    has_output = False
    spinner_stop = threading.Event()
    spinner_lock = threading.Lock()
    spinner_active = True
    started_at = time.monotonic()
    rolling_step = ""

    def _spin_loop() -> None:
        stars = ["\033[1;38;2;66;133;244m✦\033[0m", "\033[1;38;2;155;114;203m✧\033[0m", "\033[1;38;2;217;101;112m✦\033[0m"]
        idx = 0
        while not spinner_stop.is_set():
            elapsed = int(time.monotonic() - started_at)
            cols, _ = shutil.get_terminal_size((100, 30))
            with spinner_lock:
                if spinner_active:
                    prefix = f"Thinking ({elapsed}s)" if elapsed >= 1 else "Thinking..."
                    detail = f" · {_truncate_for_cols(rolling_step, max(16, cols - 26))}" if rolling_step else ""
                    sys.stdout.write(f"\r\033[2K{stars[idx % len(stars)]} \033[3;38;2;100;116;139m{prefix}{detail}\033[0m")
                    sys.stdout.flush()
            idx += 1
            spinner_stop.wait(0.16)

    def clear_spinner() -> None:
        nonlocal spinner_active
        spinner_stop.set()
        with spinner_lock:
            if spinner_active:
                sys.stdout.write("\r\033[2K")
                sys.stdout.flush()
                spinner_active = False

    threading.Thread(target=_spin_loop, daemon=True).start()
    try:
        with client.stream("POST", url, headers=headers, json=payload, timeout=None) as resp:
            if resp.status_code != 200:
                clear_spinner()
                console.print(f"[bold #ef4444]HTTP {resp.status_code}:[/] {resp.read().decode('utf-8', errors='replace')}")
                return 1
            buf = ""
            decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
            for chunk_bytes in resp.iter_bytes(chunk_size=128):
                if not chunk_bytes:
                    continue
                buf += decoder.decode(chunk_bytes, final=False)
                while "\n" in buf:
                    line, buf = buf.split("\n", 1)
                    line = line.strip()
                    if not line or not line.startswith("data: "):
                        continue
                    try:
                        frame = json.loads(line[6:])
                    except Exception:
                        continue
                    for cand in frame.get("candidates") or []:
                        for part in (cand.get("content") or {}).get("parts") or []:
                            txt = part.get("text")
                            if not txt:
                                continue
                            has_output = True
                            if part.get("thought"):
                                latest = renderer.record_thought(txt)
                                if not hide_thoughts:
                                    if expand_thoughts:
                                        clear_spinner()
                                        renderer.emit_thought_expanded(txt)
                                    elif latest:
                                        with spinner_lock:
                                            rolling_step = latest
                            else:
                                if not has_answer:
                                    clear_spinner()
                                    if not hide_thoughts:
                                        renderer.finalize_collapsed_thought_summary()
                                    has_answer = True
                                answer_chunks.append(txt)
                                renderer.emit_answer(txt)
            buf += decoder.decode(b"", final=True)
        clear_spinner()
        if not has_answer and renderer.thought_steps and not expand_thoughts and not hide_thoughts:
            renderer.finalize_collapsed_thought_summary()
        renderer.flush()
        if last_trace_store is not None:
            last_trace_store.update({
                "prompt": prompt,
                "answer": "".join(answer_chunks),
                "steps": list(renderer.thought_steps),
                "elapsed_s": renderer.thought_elapsed_s or max(1, int(time.monotonic() - started_at)),
            })
        if not has_output:
            console.print("[#64748b](empty response)[/]")
        return 0
    except KeyboardInterrupt:
        clear_spinner()
        renderer.flush()
        try:
            client.post(f"{base_url}/api/turn/stop", timeout=3.0)
        except Exception:
            pass
        console.print(t("cli.stream.aborted"))
        return 130
    except Exception as exc:
        clear_spinner()
        renderer.flush()
        console.print(f"\n[bold #ef4444]Bridge connection error:[/] {exc}")
        return 1


def run_classic_tui(cli_mod: Any, client: httpx.Client, base_url: str, token: str) -> int:
    cli_mod.install_windows_close_hook()
    console = Console()
    sys.stdout.write("\033[3J\033[2J\033[H")
    sys.stdout.flush()
    cli_mod.HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)

    state_cache: Dict[str, Any] = {"data": cli_mod.fetch_state(client, base_url), "ts": time.monotonic()}
    last_trace: Dict[str, Any] = {"steps": [], "elapsed_s": 0}
    turn_history: list[Dict[str, Any]] = []
    trace_mode = "collapsed"
    cfg = (state_cache["data"] or {}).get("config") if isinstance(state_cache["data"], dict) else None
    if cfg:
        set_language(get_language(cfg))
    print_banner(console, base_url, state_cache["data"])
    start_background_update_check(cli_mod.PROJECT_ROOT, current_version=APP_VERSION, config=cfg)

    kb = KeyBindings()

    @kb.add("enter")
    def _accept(event) -> None:
        buf = event.current_buffer
        if cli_mod._is_shift_pressed_win32():
            buf.insert_text("\n")
            return
        if buf.complete_state and buf.complete_state.completions:
            comp = buf.complete_state.current_completion or buf.complete_state.completions[0]
            before_text = buf.text
            buf.apply_completion(comp)
            if buf.text != before_text:
                if buf.text.strip().lower() in SLASH_SUBCOMMANDS and not buf.text.endswith(" "):
                    buf.insert_text(" ")
                    buf.start_completion(select_first=False)
                return
            buf.cancel_completion()
        buf.validate_and_handle()

    @kb.add("escape", "enter")
    @kb.add("c-j")
    def _newline(event) -> None:
        event.current_buffer.insert_text("\n")

    @kb.add("c-t", eager=True)
    def _open_trace(event) -> None:
        if not any(item.get("steps") for item in turn_history):
            run_in_terminal(lambda: console.print(t("cli.trace.none_viewable")))
            return
        run_in_terminal(lambda: show_trace_overlay(turn_history))

    @kb.add("f2", eager=True)
    @kb.add("c-o", eager=True)
    def _cycle_trace(event) -> None:
        nonlocal trace_mode
        order = ["collapsed", "hidden", "expanded"]
        trace_mode = order[(order.index(trace_mode) + 1) % len(order)]
        labels = {"collapsed": t("cli.trace.mode_collapsed_f2"), "hidden": t("cli.trace.mode_hidden_f2"), "expanded": t("cli.trace.mode_expanded_f2")}
        run_in_terminal(lambda: console.print(labels[trace_mode]))

    reserved_cmds = tuple(c.split(" ", 1)[0] for c, _ in get_slash_commands())
    feature_router = FeatureRouter(project_root=cli_mod.PROJECT_ROOT, cwd=Path.cwd(), reserved_commands=reserved_cmds)

    def _send_turn(prompt_text: str) -> Tuple[int, str]:
        prepared = feature_router.preprocess_prompt(prompt_text, console)
        console.print()
        rc = stream_rich(console, client, base_url, token, prepared, trace_mode=trace_mode, last_trace_store=last_trace)
        if last_trace.get("steps"):
            turn_history.append({"turn_no": len(turn_history) + 1, "prompt": last_trace.get("prompt") or prepared, "steps": list(last_trace["steps"]), "elapsed_s": int(last_trace.get("elapsed_s") or 1)})
        console.print()
        state_cache["ts"] = 0.0
        return rc, str(last_trace.get("answer") or "")

    pt_style = PTStyle.from_dict({
        "prompt": "bold #cbd5e1",
        "bottom-toolbar": "noreverse #94a3b8",
        "completion-menu.completion": "noreverse bg:#1e222a #e2e8f0",
        "completion-menu.completion.current": "noreverse bg:#2563eb #ffffff bold",
    })
    session: PromptSession[str] = PromptSession(
        history=FileHistory(str(cli_mod.HISTORY_PATH)),
        completer=SlashCompleter(extra_provider=feature_router.extra_slash_entries),
        complete_while_typing=True,
        reserve_space_for_menu=10,
        style=pt_style,
        key_bindings=kb,
        bottom_toolbar=lambda: build_bottom_toolbar(state_cache, client, base_url, fetch_state_fn=cli_mod.fetch_state),
        refresh_interval=2.0,
    )

    while True:
        console.print(Rule(style="#3f4654"))
        try:
            user_in = session.prompt([("class:prompt", "❯ ")]).strip()
        except KeyboardInterrupt:
            continue
        except EOFError:
            return 0
        if not user_in:
            continue
        low = user_in.lower()
        if low in {"/exit", "/quit", "exit", "quit"}:
            console.print(t("cli.exit.stopping"))
            cli_mod.shutdown_all_processes()
            return 0
        if low in {"/ui", "/panel", "/companion"}:
            cli_mod.launch_companion_ui(console)
            continue
        if low == "/lang" or low.startswith("/lang "):
            arg = low.split(" ", 1)[1].strip() if " " in low else ""
            avail = ", ".join(available_languages())
            if not arg:
                console.print(t("cli.lang.current", lang=get_language(), available=avail))
            elif arg in available_languages():
                console.print(t("cli.lang.switched", lang=set_language(arg)))
            else:
                console.print(t("cli.lang.unsupported", lang=arg, available=avail))
            continue
        if low == "/trace":
            print_full_trace(console, last_trace["steps"], last_trace["elapsed_s"])
            continue
        if low in {"/browser", "/webwindow"} or low.startswith("/browser "):
            arg = low.split(" ", 1)[1].strip() if " " in low else "toggle"
            cli_mod.toggle_browser_window(console, client, base_url, arg if arg in {"show", "hide", "toggle", "start", "open", "relaunch", "restart"} else "toggle")
            state_cache["ts"] = 0.0
            continue
        if low in {"/help", "help", "?"}:
            print_help(console)
            continue
        if low in {"/cls", "/clear screen"}:
            console.clear()
            print_banner(console, base_url, cli_mod.fetch_state(client, base_url))
            continue

        handled, expanded_prompt = feature_router.handle_command(
            user_in=user_in, console=console, client=client, base_url=base_url,
            send_turn=_send_turn, fetch_state=lambda: cli_mod.fetch_state(client, base_url),
        )
        if handled:
            if expanded_prompt:
                _send_turn(expanded_prompt)
            continue
        _send_turn(user_in)
