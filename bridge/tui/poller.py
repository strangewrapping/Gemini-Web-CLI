"""Background state poller and spinner/autoscroll ticker for the full-screen TUI."""

from __future__ import annotations

import threading
import time
from typing import Any

from bridge.i18n import get_language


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
                rm = sess.client.get(f"{sess.base_url}/api/mcp/status", timeout=1.0)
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
                    (mcp_st.get("state"), mcp_st.get("pid"), mcp_st.get("mode")) if mcp_st else sess.cli_mod._read_solo_lsm_badge(),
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
