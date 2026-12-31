"""Background state poller and spinner/autoscroll ticker for the full-screen TUI."""

from __future__ import annotations

import ctypes
import os
import threading
import time
from typing import Any

from bridge.i18n import get_language

_VK_CONTROL = 0x11
_VK_MENU = 0x12
_VK_V = 0x56
_CF_BITMAP = 2
_CF_DIB = 8
_CF_UNICODETEXT = 13
_CF_HDROP = 15
_CF_DIBV5 = 17


def _is_our_terminal_foreground(user32: Any, kernel32: Any) -> bool:
    """True only when the active foreground window is our console or our WT tab."""
    try:
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False
        con_hwnd = kernel32.GetConsoleWindow()
        if con_hwnd and hwnd == con_hwnd:
            return True
        cls_buf = ctypes.create_unicode_buffer(128)
        user32.GetClassNameW(hwnd, cls_buf, 128)
        cls_name = cls_buf.value
        if cls_name not in {"CASCADIA_HOSTING_WINDOW_CLASS", "ConsoleWindowClass", "PseudoConsoleWindow"}:
            return False
        title_buf = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, title_buf, 256)
        return "gemini web bridge" in title_buf.value.lower()
    except Exception:
        return False


def _clipboard_has_image_or_file(user32: Any, cf_png: int) -> bool:
    """True when clipboard holds an image (without plain text) or copied file list."""
    try:
        if user32.IsClipboardFormatAvailable(_CF_HDROP):
            return True
        has_img = bool(
            (cf_png and user32.IsClipboardFormatAvailable(cf_png))
            or user32.IsClipboardFormatAvailable(_CF_DIBV5)
            or user32.IsClipboardFormatAvailable(_CF_DIB)
            or user32.IsClipboardFormatAvailable(_CF_BITMAP)
        )
        if not has_img:
            return False
        return not bool(user32.IsClipboardFormatAvailable(_CF_UNICODETEXT))
    except Exception:
        return False


def _start_win_ctrl_v_watcher(sess: Any, stop_ev: threading.Event) -> None:
    """Catch Ctrl+V image/file pastes swallowed by Windows Terminal."""
    if os.name != "nt":
        return

    def _watcher() -> None:
        try:
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
            user32.GetAsyncKeyState.restype = ctypes.c_short
            user32.GetForegroundWindow.argtypes = []
            user32.GetForegroundWindow.restype = ctypes.c_void_p
            kernel32.GetConsoleWindow.argtypes = []
            kernel32.GetConsoleWindow.restype = ctypes.c_void_p
            user32.GetClassNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
            user32.GetClassNameW.restype = ctypes.c_int
            user32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
            user32.GetWindowTextW.restype = ctypes.c_int
            user32.IsClipboardFormatAvailable.argtypes = [ctypes.c_uint]
            user32.IsClipboardFormatAvailable.restype = ctypes.c_int
            user32.RegisterClipboardFormatW.argtypes = [ctypes.c_wchar_p]
            user32.RegisterClipboardFormatW.restype = ctypes.c_uint
            cf_png = int(user32.RegisterClipboardFormatW("PNG") or 0)
        except Exception:
            return

        prev_v = False
        last_fired = 0.0
        while not stop_ev.is_set():
            stop_ev.wait(0.035)
            if stop_ev.is_set():
                break
            try:
                v_down = bool(user32.GetAsyncKeyState(_VK_V) & 0x8000)
                if not v_down:
                    prev_v = False
                    continue
                if prev_v:
                    continue
                prev_v = True
                ctrl_down = bool(user32.GetAsyncKeyState(_VK_CONTROL) & 0x8000)
                alt_down = bool(user32.GetAsyncKeyState(_VK_MENU) & 0x8000)
                if not ctrl_down or alt_down:
                    continue
                if sess.trace_overlay_open or sess.input_buffer is None:
                    continue
                if not _is_our_terminal_foreground(user32, kernel32):
                    continue
                if not _clipboard_has_image_or_file(user32, cf_png):
                    continue
                now = time.monotonic()
                if (now - last_fired) < 0.35:
                    continue
                # Wait briefly so native prompt_toolkit c-v / BracketedPaste wins if active.
                stop_ev.wait(0.045)
                if stop_ev.is_set():
                    break
                if (time.monotonic() - float(getattr(sess.paste, "last_paste_ts", 0.0))) < 0.35:
                    continue
                last_fired = time.monotonic()

                def _dispatch_paste() -> None:
                    if (time.monotonic() - float(getattr(sess.paste, "last_paste_ts", 0.0))) < 0.35:
                        return
                    sess.paste.paste_into_composer(sess.input_buffer)

                app = getattr(sess, "app", None)
                loop = getattr(app, "loop", None) if app is not None else None
                if loop is not None and loop.is_running():
                    loop.call_soon_threadsafe(_dispatch_paste)
                else:
                    _dispatch_paste()
            except Exception:
                continue

    threading.Thread(target=_watcher, daemon=True).start()


def start_background_threads(sess: Any, stop_ev: threading.Event) -> None:
    """Start state sync poller (0 redraws when idle) and spinner/autoscroll ticker."""

    def _state_poller() -> None:
        poll_started = time.monotonic()
        last_sig: Any = None
        while not stop_ev.is_set():
            wait_s = 0.6 if (sess.announced_resume_ts == 0.0 and (time.monotonic() - poll_started) < 16.0) else 2.0
            stop_ev.wait(wait_s)
            if stop_ev.is_set():
                break
            st = sess.cli_mod.fetch_state(sess.client, sess.base_url)
            mcp_st: dict = {}
            try:
                cli_cwd_now = str(getattr(getattr(sess, "feature_router", None), "cwd", "") or "")
                rm = sess.client.get(f"{sess.base_url}/api/mcp/status", params={"cwd": cli_cwd_now}, timeout=1.0)
                if rm.status_code == 200:
                    mcp_st = (rm.json() or {}).get("mcp") or {}
            except Exception:
                pass
            with sess.state_lock:
                sess.state_cache["data"] = st
                sess.state_cache["ts"] = time.monotonic()
                if mcp_st:
                    sess.mcp_status = mcp_st
            need_redraw = False
            if isinstance(st, dict):
                ui_cfg = (st.get("config") or {}).get("ui") if isinstance(st.get("config"), dict) else None
                remote_theme = str((ui_cfg or {}).get("theme") or "").strip().lower()
                if remote_theme in {"dark", "light"} and remote_theme != sess.cli_mod.get_ui_theme():
                    sess.apply_theme(remote_theme, persist=False, notify=True)
                    need_redraw = True
                remote_lang = str((ui_cfg or {}).get("language") or "").strip().lower()
                if remote_lang in {"zh", "en"} and remote_lang != get_language():
                    sess.apply_language(remote_lang, persist=False, notify=True)
                    need_redraw = True
                sess_st = st.get("session") or {}
                resumed = sess_st.get("last_resumed_session")
                if isinstance(resumed, dict) and resumed.get("ok"):
                    rts = float(resumed.get("ts") or 0.0)
                    if rts > sess.announced_resume_ts:
                        sess.announced_resume_ts = rts
                        need_redraw = True
                        if not sess.answer_history and not sess.is_busy():
                            sess.transcript.clear()
                            sess.emit_banner()
                            sess.cached_resume_card_shown = False
                        elif not sess.cached_resume_card_shown:
                            r_title = str(resumed.get("title") or ("Last Session" if get_language() == "en" else "最近会话"))
                            r_turns = int(sess_st.get("turn_count") or resumed.get("turns") or 0)
                            r_pct = int(sess_st.get("context_pct") or 0)
                            c = sess.make_console()
                            for ln in sess.cli_mod.render_resumed_session_card(
                                r_title, r_turns, r_pct, resumed.get("preview"), width=max(60, sess.transcript.last_width - 2)
                            ):
                                c.print(ln)
                            c.print()
                            sess.writer.flush()
                ext = st.get("extension") or {}
                cfg_p = st.get("config") or {}
                off = (st.get("usage") or {}).get("official") or {}
                sig = (
                    bool(st.get("ok")),
                    bool(st.get("extension_connected")),
                    bool(sess_st.get("busy")),
                    str(cfg_p.get("permission_mode") or ""),
                    str(ext.get("active_model") or ""),
                    str(ext.get("chat_mode") or ""),
                    str(ext.get("thinking_level") or ""),
                    int(sess_st.get("turn_count") or 0),
                    int(sess_st.get("context_pct") or 0),
                    off.get("currentPct"),
                    (mcp_st.get("state"), mcp_st.get("enabled"), mcp_st.get("web_chip_state"), mcp_st.get("pid"), mcp_st.get("mode")) if mcp_st else sess.cli_mod._read_solo_lsm_badge(),
                )
            else:
                sig = None
            if need_redraw or sig != last_sig:
                last_sig = sig
                sess.invalidate()

    def _spinner_ticker() -> None:
        while not stop_ev.is_set():
            did_scroll = sess.transcript.tick_drag_autoscroll()
            if sess.is_busy():
                sess.invalidate()
                stop_ev.wait(0.10)
            elif did_scroll:
                stop_ev.wait(0.07)
            else:
                if sess.toast_state["text"] and time.monotonic() >= sess.toast_state["until"]:
                    sess.toast_state["text"] = ""
                    sess.invalidate()
                stop_ev.wait(0.12)

    threading.Thread(target=_state_poller, daemon=True).start()
    threading.Thread(target=_spinner_ticker, daemon=True).start()
    _start_win_ctrl_v_watcher(sess, stop_ev)
