"""Regression tests for TUI Ctrl+V screenshot paste and Alt+S / /steer queue promotion."""

from __future__ import annotations

import threading
from types import SimpleNamespace

from prompt_toolkit.buffer import Buffer
from prompt_toolkit.data_structures import Point
from prompt_toolkit.mouse_events import MouseButton, MouseEvent, MouseEventType

from bridge.tui import clipboard as clip_mod
from bridge.tui.app import _ComposerBufferControl
from bridge.tui.keybindings import build_keybindings
from bridge.tui.poller import _CF_DIB, _CF_HDROP, _CF_UNICODETEXT, _clipboard_has_image_or_file
from bridge.tui.session import TuiSession


def test_screenshot_ctrl_v_paste_chip_and_composer_right_click(monkeypatch, tmp_path):
    fake_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16 + b"\x00\x00\x00\x00IEND\xaeB`\x82"
    monkeypatch.setattr(clip_mod, "clipboard_get_image_bytes", lambda: (fake_png, ".png", "shot.png"))
    toasts = []
    pm = clip_mod.PasteManager(
        client=SimpleNamespace(post=lambda *a, **k: SimpleNamespace(status_code=500)),
        base_url="http://127.0.0.1:18765",
        project_root=tmp_path,
        show_toast=lambda msg, dur=2.0: toasts.append(msg),
        invalidate=lambda: None,
    )
    buf = Buffer()
    assert pm.last_paste_ts == 0.0
    pm.paste_into_composer(buf)
    assert pm.last_paste_ts > 0.0
    assert "[Image #1]" in buf.text
    expanded = pm.expand_chips(buf.text)
    assert "@img:" in expanded and "shot.png" in expanded

    clicked = []
    ctrl = _ComposerBufferControl(buffer=buf, on_right_click=lambda: clicked.append(True))
    ctrl.mouse_handler(
        MouseEvent(position=Point(0, 0), event_type=MouseEventType.MOUSE_UP, button=MouseButton.RIGHT, modifiers=frozenset())
    )
    assert clicked == [True]

    u_img_only = SimpleNamespace(IsClipboardFormatAvailable=lambda fmt: fmt == _CF_DIB)
    u_word_txt = SimpleNamespace(IsClipboardFormatAvailable=lambda fmt: fmt in {_CF_DIB, _CF_UNICODETEXT})
    u_file_drop = SimpleNamespace(IsClipboardFormatAvailable=lambda fmt: fmt == _CF_HDROP)
    assert _clipboard_has_image_or_file(u_img_only, 0) is True
    assert _clipboard_has_image_or_file(u_word_txt, 0) is False
    assert _clipboard_has_image_or_file(u_file_drop, 0) is True


def test_alt_s_and_bare_steer_promote_queued_message():
    aborted = []
    lines = []
    toasts = []

    sess = object.__new__(TuiSession)
    sess.queue_lock = threading.Lock()
    sess.busy_lock = threading.Lock()
    sess.busy_state = {"busy": True, "steering": False, "abort": threading.Event()}
    sess.pending_queue = [{"display": "stop and give me ps1", "expanded": "stop and give me ps1", "steer": False}]
    sess.trace_overlay_open = False
    sess.pending_approval = {"active": False}
    sess.cli_mod = SimpleNamespace(
        _truncate_for_cols=lambda s, n: s[:n],
        get_ui_theme=lambda: "light",
    )
    sess.transcript = SimpleNamespace(append_ansi_lines=lambda text, **_kw: lines.append(text))
    sess.show_toast = lambda msg, duration_s=2.0: toasts.append(msg)
    sess.trigger_instant_abort = lambda: aborted.append(True)
    sess.input_buffer = Buffer()

    # 1) Alt+S with empty composer promotes queued item #1 to immediate steer.
    kb = build_keybindings(sess)
    alt_s_handlers = [b.handler for b in kb.bindings if b.keys == ("escape", "s")]
    assert len(alt_s_handlers) == 1
    alt_s_handlers[0](SimpleNamespace(current_buffer=sess.input_buffer))

    assert sess.pending_queue[0]["steer"] is True
    assert sess.busy_state["steering"] is True
    assert aborted == [True]
    assert any("排队转插话" in ln or "Steer queued" in ln for ln in lines)

    # 2) Bare /steer also promotes queued item #1 when busy.
    aborted.clear()
    sess.pending_queue[0]["steer"] = False
    sess.busy_state["steering"] = False
    sess.submit("/steer")
    assert sess.pending_queue[0]["steer"] is True
    assert sess.busy_state["steering"] is True
    assert aborted == [True]
