"""Keyboard bindings for the full-screen TUI."""

from __future__ import annotations

import threading
import time
from typing import Any

from prompt_toolkit.buffer import Buffer
from prompt_toolkit.completion import CompleteEvent
from prompt_toolkit.filters import Condition
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.keys import Keys

from bridge.constants import VALID_PERMISSION_MODES
from bridge.i18n import t

from .clipboard import clipboard_set
from .commands import resolve_approval_async, set_permission_mode_sync

_CMDS_EXPECTING_ARG = {
    "/think", "/effort", "/model", "/mode", "/perm", "/permissions", "/mcp", "/lsm",
    "/browser", "/cd", "/add-dir", "/copy", "/rewind", "/checkpoint", "/plan",
    "/goal", "/resume", "/lang", "/trace", "/memory", "/review", "/tui", "/theme",
    "/steer", "/queue",
}


_APPROVAL_ACTIONS = ("allow_once", "always_allow", "deny")


def build_keybindings(sess: Any) -> KeyBindings:
    kb = KeyBindings()

    def _approval_nav_active() -> bool:
        return (
            bool(sess.pending_approval.get("active"))
            and not sess.trace_overlay_open
            and sess.input_buffer is not None
            and not sess.input_buffer.text
        )

    def _apply_completion_only(buf: Buffer, *, sync_fallback: bool = False) -> bool:
        cs = buf.complete_state
        comp = None
        if cs and cs.completions:
            comp = cs.current_completion or cs.completions[0]
        elif sync_fallback:
            raw_s = buf.text.lstrip()
            if raw_s.startswith("/") and " " not in raw_s.strip():
                comps = list(sess.slash_completer.get_completions(buf.document, CompleteEvent()))
                if comps and comps[0].text.lower() != raw_s.strip().lower():
                    comp = comps[0]
        if comp is None:
            return False

        before_text = buf.text
        buf.apply_completion(comp)
        if buf.text != before_text:
            if buf.text.strip().lower() in _CMDS_EXPECTING_ARG and not buf.text.endswith(" "):
                buf.insert_text(" ")
                buf.start_completion(select_first=False)
            sess.invalidate()
            return True
        buf.cancel_completion()
        return False

    @kb.add("enter")
    def _on_enter(event) -> None:
        if sess.trace_overlay_open:
            sess.trace_overlay_open = False
            sess.invalidate()
            return
        buf = event.current_buffer
        if not buf.text.strip() and bool(sess.pending_approval.get("active")):
            idx = int(sess.pending_approval.get("selected_idx") or 0) % len(_APPROVAL_ACTIONS)
            resolve_approval_async(sess, _APPROVAL_ACTIONS[idx])
            return
        if sess.cli_mod._is_shift_pressed_win32():
            buf.insert_text("\n")
            return
        if _apply_completion_only(buf, sync_fallback=True):
            return
        text_to_send = buf.text
        if not text_to_send.strip():
            return
        expanded = sess.paste.expand_chips(text_to_send)
        sess.paste.reset_last_collapsed()
        buf.append_to_history()
        buf.reset()
        sess.submit(text_to_send, expanded)

    @kb.add("escape", "s", eager=True)
    @kb.add("escape", "S", eager=True)
    def _on_alt_s_steer(event) -> None:
        if sess.trace_overlay_open:
            return
        buf = event.current_buffer
        text_to_send = buf.text
        if not text_to_send.strip():
            if not sess.promote_queued_to_steer():
                sess.show_toast("输入插话内容后按 Alt+S，或先排队再按 Alt+S 立刻插话")
            return
        expanded = sess.paste.expand_chips(text_to_send)
        sess.paste.reset_last_collapsed()
        buf.append_to_history()
        buf.reset()
        sess.submit(text_to_send, expanded, force_steer=True)

    @kb.add("escape", "u", eager=True)
    @kb.add("escape", "U", eager=True)
    def _on_alt_u_undo_queue(event) -> None:
        if sess.trace_overlay_open:
            return
        sess.undo_queued_item(restore_to_composer=True)

    @kb.add("escape", "enter")
    @kb.add("c-j")
    @kb.add("escape", "[", "1", "3", ";", "2", "u")
    def _on_newline(event) -> None:
        if not sess.trace_overlay_open:
            event.current_buffer.insert_text("\n")

    @kb.add("tab")
    def _on_tab(event) -> None:
        buf = event.current_buffer
        if buf.complete_state and buf.complete_state.completions:
            _apply_completion_only(buf, sync_fallback=False)
        else:
            buf.start_completion(select_first=False)

    def _notify_recalled_chips(text: str) -> None:
        valid, missing = sess.paste.inspect_chips_in_text(text)
        if valid <= 0 and missing <= 0:
            return
        if missing == 0:
            sess.show_toast(f"✓ 已保留 {valid} 个历史附件引用（可直接编辑或回车重发）", 3.0)
        elif valid > 0:
            sess.show_toast(f"⚠ 历史消息中 {missing} 个附件已失效，仍保留 {valid} 个有效附件", 3.5)
        else:
            sess.show_toast(f"⚠ 历史消息中 {missing} 个附件文件已失效，请重新粘贴", 3.5)

    @kb.add("up")
    def _on_up(event) -> None:
        if sess.trace_overlay_open and sess.turn_history:
            sess.trace_overlay_idx = (sess.trace_overlay_idx - 1) % len(sess.turn_history)
            sess.invalidate()
            return
        if _approval_nav_active():
            sess.pending_approval["selected_idx"] = (int(sess.pending_approval.get("selected_idx") or 0) - 1) % len(_APPROVAL_ACTIONS)
            sess.invalidate()
            return
        buf = event.current_buffer
        cs = buf.complete_state
        if cs and cs.completions:
            cur_idx = 0 if cs.complete_index is None else cs.complete_index
            cs.go_to_index((cur_idx - 1) % len(cs.completions))
            sess.invalidate()
            return
        if buf.document.cursor_position_row == 0:
            prev_t = buf.text
            buf.history_backward()
            if buf.text != prev_t:
                _notify_recalled_chips(buf.text)
        else:
            buf.cursor_up()

    @kb.add("down")
    def _on_down(event) -> None:
        if sess.trace_overlay_open and sess.turn_history:
            sess.trace_overlay_idx = (sess.trace_overlay_idx + 1) % len(sess.turn_history)
            sess.invalidate()
            return
        if _approval_nav_active():
            sess.pending_approval["selected_idx"] = (int(sess.pending_approval.get("selected_idx") or 0) + 1) % len(_APPROVAL_ACTIONS)
            sess.invalidate()
            return
        buf = event.current_buffer
        cs = buf.complete_state
        if cs and cs.completions:
            cur_idx = -1 if cs.complete_index is None else cs.complete_index
            cs.go_to_index((cur_idx + 1) % len(cs.completions))
            sess.invalidate()
            return
        if buf.document.cursor_position_row >= buf.document.line_count - 1:
            prev_t = buf.text
            buf.history_forward()
            if buf.text != prev_t:
                _notify_recalled_chips(buf.text)
        else:
            buf.cursor_down()

    @kb.add("left")
    def _on_left(event) -> None:
        if sess.trace_overlay_open and sess.turn_history:
            sess.trace_overlay_idx = (sess.trace_overlay_idx - 1) % len(sess.turn_history)
            sess.invalidate()
            return
        event.current_buffer.cursor_left()

    @kb.add("right")
    def _on_right(event) -> None:
        if sess.trace_overlay_open and sess.turn_history:
            sess.trace_overlay_idx = (sess.trace_overlay_idx + 1) % len(sess.turn_history)
            sess.invalidate()
            return
        event.current_buffer.cursor_right()

    @kb.add("pageup")
    def _on_pgup(event) -> None:
        sess.transcript.scroll_by(-14)

    @kb.add("pagedown")
    def _on_pgdn(event) -> None:
        sess.transcript.scroll_by(14)

    @kb.add("end")
    def _on_end(event) -> None:
        if not sess.transcript.follow_bottom:
            sess.transcript.scroll_to_bottom()
        else:
            event.current_buffer.cursor_position = len(event.current_buffer.text)

    # No eager=True on escape so Alt+<key> / Ctrl+Alt+A screenshot combos are never misread as Esc!
    @kb.add("escape")
    def _on_esc(event) -> None:
        if sess.trace_overlay_open:
            sess.trace_overlay_open = False
            sess.invalidate()
            return
        if sess.transcript.clear_selection():
            return
        if event.current_buffer.complete_state:
            event.current_buffer.cancel_completion()
            return
        if sess.is_busy():
            sess.request_double_tap_abort()

    @kb.add("escape", "c-a")
    @kb.add("escape", "a")
    def _ignore_alt_a(event) -> None:
        return None

    @kb.add("s-tab", eager=True)
    def _on_shift_tab(event) -> None:
        with sess.state_lock:
            cur = str(((sess.state_cache.get("data") or {}).get("config") or {}).get("permission_mode") or "ask").lower()
        order = VALID_PERMISSION_MODES
        nxt = order[(order.index(cur) + 1) % len(order)] if cur in order else "ask"
        threading.Thread(target=set_permission_mode_sync, args=(sess, nxt), kwargs={"silent": True}, daemon=True).start()

    approval_filter = Condition(_approval_nav_active)

    @kb.add("1", filter=approval_filter, eager=True)
    def _on_approve_opt_1(event) -> None:
        sess.pending_approval["selected_idx"] = 0
        resolve_approval_async(sess, "allow_once")

    @kb.add("2", filter=approval_filter, eager=True)
    def _on_approve_opt_2(event) -> None:
        sess.pending_approval["selected_idx"] = 1
        resolve_approval_async(sess, "always_allow")

    @kb.add("3", filter=approval_filter, eager=True)
    def _on_approve_opt_3(event) -> None:
        sess.pending_approval["selected_idx"] = 2
        resolve_approval_async(sess, "deny")

    @kb.add("c-v", eager=True)
    @kb.add("escape", "v", eager=True)
    def _on_ctrl_v(event) -> None:
        if not sess.trace_overlay_open:
            sess.paste.paste_into_composer(sess.input_buffer)

    @kb.add(Keys.BracketedPaste, eager=True)
    def _on_bracketed_paste(event) -> None:
        if not sess.trace_overlay_open and event.data:
            sess.paste.handle_text_paste(sess.input_buffer, event.data)

    @kb.add(Keys.Backspace)
    def _on_backspace(event) -> None:
        buf = event.current_buffer
        if not sess.paste.try_backspace_chip(buf):
            buf.delete_before_cursor(1)

    @kb.add("c-c", eager=True)
    def _on_ctrl_c(event) -> None:
        if sess.trace_overlay_open:
            sess.trace_overlay_open = False
            sess.invalidate()
            return
        if sess.transcript.has_selection():
            sel_text = sess.transcript.get_selected_text()
            sess.transcript.clear_selection()
            if sel_text and clipboard_set(sel_text):
                sess.show_toast(f"✓ 已复制选中内容 ({len(sel_text)} 字)")
            return
        if sess.is_busy():
            sess.request_double_tap_abort()
            return
        if event.current_buffer.text:
            event.current_buffer.reset()
            return
        now = time.monotonic()
        if now - sess.ctrl_c_last_ts <= 2.0:
            sess.should_shutdown_on_exit = True
            event.app.exit(result=0)
            return
        sess.ctrl_c_last_ts = now
        sess.transcript.append_ansi_lines("\033[38;2;148;163;184m再按一次 Ctrl+C 或输入 /exit 退出并清理后台进程。\033[0m")

    @kb.add("c-d", eager=True)
    def _on_ctrl_d(event) -> None:
        if not event.current_buffer.text:
            sess.should_shutdown_on_exit = True
            event.app.exit(result=0)

    @kb.add("c-t", eager=True)
    def _on_ctrl_t(event) -> None:
        if sess.trace_overlay_open:
            sess.trace_overlay_open = False
            sess.invalidate()
            return
        if not sess.turn_history:
            sess.transcript.append_ansi_lines("\033[38;2;100;116;139m当前暂无可查看的思考轨迹。\033[0m")
            return
        sess.trace_overlay_idx = len(sess.turn_history) - 1
        sess.trace_overlay_open = True
        sess.invalidate()

    @kb.add("f2", eager=True)
    @kb.add("c-o", eager=True)
    def _on_f2(event) -> None:
        order = ["collapsed", "hidden", "expanded"]
        sess.trace_mode = order[(order.index(sess.trace_mode) + 1) % len(order)]
        labels = {
            "collapsed": t("cli.trace.mode_collapsed_f2"),
            "hidden": t("cli.trace.mode_hidden_f2"),
            "expanded": t("cli.trace.mode_expanded_f2"),
        }
        c = sess.make_console()
        c.print(labels[sess.trace_mode])
        sess.writer.flush()

    return kb
