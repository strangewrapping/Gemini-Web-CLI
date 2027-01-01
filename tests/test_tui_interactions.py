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

    # Chips adjacent to Chinese punctuation without spaces must still parse cleanly
    from bridge.gemini_sse import extract_latest_user_turn
    fake_png_2 = b"\x89PNG\r\n\x1a\n" + b"\x01" * 16 + b"\x00\x00\x00\x00IEND\xaeB`\x82"
    monkeypatch.setattr(clip_mod, "clipboard_get_image_bytes", lambda: (fake_png_2, ".png", "shot2.png"))
    pm.paste_into_composer(buf)
    raw_glued = "[Image #1]，然后动作[Image #2]，按理说"
    exp_glued = pm.expand_chips(raw_glued)
    parsed = extract_latest_user_turn({"contents": [{"role": "user", "parts": [{"text": exp_glued}]}]})
    assert not parsed.image_errors and len(parsed.images) == 2
    assert "然后动作" in parsed.text and "按理说" in parsed.text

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


def test_persisted_context_metrics_survive_restart_and_virtualized_dom(monkeypatch, tmp_path):
    from bridge import server as srv
    from bridge.srv.handoff import _sync_session_from_extracted

    monkeypatch.setattr(srv, "LAST_SESSION_PATH", tmp_path / "last_session.json")
    srv.state.session.reset()

    url_long = "https://gemini.google.com/app/a7319db1dc94f22f"
    srv.state.record_last_session(
        "default", url_long, "Docker 部署与气泡优化",
        turns=96, ctx_pct=58, est_in=25000, est_out=32000, tool_cards=45,
    )

    # Simulate CLI restart + Chrome virtualized DOM only exposing recent 44 turns (~7%).
    srv.state.session.reset()
    _sync_session_from_extracted(
        srv.state,
        {
            "url": url_long,
            "messages": [{"role": "user", "text": "hello"}, {"role": "assistant", "text": "ok"}],
            "contextStats": {"turns": 44, "estInTokens": 5000, "estOutTokens": 12000, "toolCards": 0},
        },
    )
    assert srv.state.session.turn_count == 96
    assert srv.state.session.est_input_tokens == 25000
    assert srv.state.session.est_output_tokens == 32000
    assert srv.state.session.tool_card_count == 45
    assert srv.state.session.total_est_tokens(2000) == 147000

    # Switching to a different new conversation starts clean (does not inherit old 96 turns).
    srv.state.session.reset()
    assert srv.state.restore_session_metrics_for_conv("default", "https://gemini.google.com/app/newchat999999") is False
    assert srv.state.session.turn_count == 0
    assert srv.state.session.total_est_tokens(2000) == 0


def test_new_chat_never_inherits_previous_conversation_load(monkeypatch, tmp_path):
    from bridge import server as srv
    from bridge.srv.state import ExtensionConnection
    from bridge.srv.ws_extension import _apply_hello_update

    monkeypatch.setattr(srv, "LAST_SESSION_PATH", tmp_path / "last_session.json")
    srv.state.session.reset()

    old_url = "https://gemini.google.com/app/oldheavy111111"
    new_url = "https://gemini.google.com/app/brandnew222222"
    srv.state.record_last_session(
        "default", old_url, "Old Heavy Chat",
        turns=104, ctx_pct=100, est_in=90000, est_out=110000, tool_cards=32,
    )
    conn = ExtensionConnection(ws=SimpleNamespace(), client_id="ext_ctx", profile_id="default", url=old_url)
    _apply_hello_update(srv.state, conn, {"url": old_url, "userTurns": 40})
    assert srv.state.session.conv_id == "oldheavy111111"
    assert srv.state.session.turn_count == 104

    # 1) Navigating to blank /app new chat MUST reset stale 104-turn metrics immediately.
    _apply_hello_update(srv.state, conn, {"url": "https://gemini.google.com/app", "userTurns": 0})
    assert srv.state.session.conv_id == ""
    assert srv.state.session.turn_count == 0
    assert srv.state.session.total_est_tokens(2000) == 0

    # 2) Even if HELLO to /app was skipped and TURN_DONE / bind jumps directly from old -> new conv_id, it resets.
    srv.state.bind_session_conversation(old_url, profile_id="default", restore=True)
    assert srv.state.session.turn_count == 104
    srv.state.bind_session_conversation(new_url, profile_id="default", restore=True)
    assert srv.state.session.conv_id == "brandnew222222"
    assert srv.state.session.turn_count == 0
    assert srv.state.session.total_est_tokens(2000) == 0


def test_companion_pin_endpoint_and_config_persistence(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi.testclient import TestClient
    from bridge import server as srv
    from bridge.srv import routes_session as rs_mod

    state_box = {"pinned": False, "calls": []}

    def fake_pin(_profile_dir: str, action: str):
        state_box["calls"].append(action)
        if action == "status":
            return {"ok": True, "windows": 1, "pinned": state_box["pinned"], "error": ""}
        if action == "pin":
            state_box["pinned"] = True
        elif action == "unpin":
            state_box["pinned"] = False
        else:
            state_box["pinned"] = not state_box["pinned"]
        return {"ok": True, "windows": 1, "pinned": state_box["pinned"], "error": ""}

    monkeypatch.setattr(rs_mod, "_control_windows_companion_pin", fake_pin)
    monkeypatch.setattr(rs_mod, "_control_linux_companion_pin", fake_pin)
    monkeypatch.setattr(rs_mod.os, "name", "nt")

    with TestClient(srv.app) as client:
        r_bad = client.post("/api/companion/pin", json={"action": "invalid"})
        assert r_bad.status_code == 400

        r1 = client.post("/api/companion/pin", json={"action": "toggle"})
        assert r1.status_code == 200
        assert r1.json() == {"ok": True, "windows": 1, "pinned": True, "error": ""}
        assert srv.state.config["ui"]["companion_pinned"] is True

        r_st = client.post("/api/companion/pin", json={"action": "status"})
        assert r_st.status_code == 200
        assert r_st.json()["pinned"] is True

        r2 = client.post("/api/companion/pin", json={"action": "unpin"})
        assert r2.status_code == 200
        assert r2.json()["pinned"] is False
        assert srv.state.config["ui"]["companion_pinned"] is False


def test_project_memory_appends_below_prompt_and_skips_after_resume(tmp_path) -> None:
    from bridge.features.memory import ProjectMemory, wrap_prompt_with_memory
    from bridge.features.router import FeatureRouter
    from bridge.srv.handoff import _build_preview_from_messages

    (tmp_path / "AGENTS.md").write_text("# My Rules\nRule 1", encoding="utf-8")
    console = SimpleNamespace(print=lambda *a, **k: None)

    # 1) User prompt stays on top so /mcp stays at index 0 and bubble top matches user input.
    wrapped = wrap_prompt_with_memory("/mcp 都满意，保存了", ProjectMemory(tmp_path / "AGENTS.md", "# My Rules"))
    assert wrapped.startswith("/mcp 都满意，保存了\n")
    assert "[Project Memory loaded from `AGENTS.md`" in wrapped

    # 2) /resume marks memory injected so resuming an existing chat does not re-dump AGENTS.md.
    r = FeatureRouter(tmp_path, tmp_path, reserved_commands=set())
    assert r.preprocess_prompt("/resume 1", console) == "/resume 1"
    out = r.preprocess_prompt("/mcp 都满意，保存了", console)
    assert out == "/mcp 都满意，保存了"

    # 3) Preview builder strips both old (prepended) and new (appended) project memory blocks.
    prev = _build_preview_from_messages(
        [
            {"role": "user", "text": "[Project Memory loaded from `AGENTS.md`]\nrules\n---\n旧消息正文"},
            {"role": "user", "text": "新消息正文\n\n---\n[Project Memory loaded from `AGENTS.md`]\nrules"},
        ],
        limit=2,
    )
    assert [p["text"] for p in prev] == ["旧消息正文", "新消息正文"]


def test_code_card_streamer_keeps_multiline_and_nested_fences_inside_collapsible_card():
    from bridge import cli as cli_mod
    from bridge.tui.code_cards import TuiMarkdownStreamer
    from bridge.tui.transcript import TranscriptControl

    tr = TranscriptControl(on_change=lambda: None)
    blocks = []
    st = TuiMarkdownStreamer(tr, cli_mod, code_blocks_store=blocks)

    # 1) 8-line Python block with CSS `* {` and trailing closing fence without final newline
    st.feed("```python\nimport os\nimport weasyprint\nBASE_CSS = '''\n* { margin: 0; }\n/* comment */\n'''\nprint(1)\nprint(2)\n```")
    st.flush()
    assert len(blocks) == 1
    assert blocks[0]["lang"] == "python"
    assert "```" not in blocks[0]["code"]
    assert len(blocks[0]["code"].splitlines()) == 8
    # All non-blank logical lines must belong to the code card block (zero spilled prose lines)
    spilled = [
        (i, tr._logical_blocks[i], "".join(t for _, t in frags))
        for i, frags in enumerate(tr._logical_lines)
        if "".join(t for _, t in frags).strip() and not (tr._logical_blocks[i] or "").startswith("code_")
    ]
    assert spilled == [], f"code lines leaked outside code card: {spilled}"

    # 2) 4-backtick outer fence containing inner 3-backtick lines must stay in one card
    st.feed("\n````markdown\nline1\n```python\nx = 1\n```\nline2\n`````\n")
    st.flush()
    assert len(blocks) == 2
    assert "```python" in blocks[1]["code"] and "line2" in blocks[1]["code"]

    # 3) Unclosed code block with trailing non-fence line at EOF preserves final line on flush
    st.feed("\n```sh\necho hi\necho tail")
    st.flush()
    assert len(blocks) == 3
    assert blocks[2]["code"] == "echo hi\necho tail"
    assert st.in_code is False


def test_turn_engine_sliding_inactivity_timeout_allows_long_active_task(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock
    from bridge import server
    from bridge.srv.turn_engine import execute_web_turn

    ext = server.ExtensionConnection(
        ws=SimpleNamespace(send_text=AsyncMock()),
        client_id="ext_long_1",
        profile_id="default",
        url="https://gemini.google.com/app/long1234",
        editor_ready=True,
    )
    monkeypatch.setattr(server.state, "extensions", {"ext_long_1": ext})
    monkeypatch.setattr(
        server.state,
        "config",
        {
            "profiles": {"active": "default", "items": {"default": {}}},
            "stream": {"turn_timeout_s": 0.2, "max_turn_timeout_s": 2.0, "settle_ms": 50},
            "mcp_prefix": {"mode": "manual"},
        },
    )
    monkeypatch.setattr(server.state, "broadcast_companion", AsyncMock())
    monkeypatch.setattr(server.state, "record_usage_event", lambda *a, **kw: None)

    async def _run_active():
        async def _feeder():
            for _ in range(30):
                if server.state.active_turn_queues:
                    break
                await asyncio.sleep(0.01)
            q = next(iter(server.state.active_turn_queues.values()))
            for step in range(4):
                await asyncio.sleep(0.11)
                await q.put({"type": "THOUGHT_DELTA", "delta": f"step {step}\n"})
            await asyncio.sleep(0.05)
            await q.put({"type": "TURN_DONE", "finalText": "长任务完成"})

        feeder_task = asyncio.create_task(_feeder())
        evs = [ev async for ev in execute_web_turn(server.state, ext, "do long job", [], apply_prefix=False)]
        await feeder_task
        return evs

    evs_ok = asyncio.run(_run_active())
    assert any(e["kind"] == "done" and "长任务完成" in e["final_text"] for e in evs_ok)
    assert not any(e["kind"] == "error" for e in evs_ok)

    # Truly stalled task (zero events past turn_timeout_s + slack) must still time out cleanly
    async def _run_stalled():
        return [ev async for ev in execute_web_turn(server.state, ext, "stall job", [], apply_prefix=False)]

    evs_stall = asyncio.run(_run_stalled())
    assert any(e["kind"] == "error" and e["code"] == "timeout" for e in evs_stall)
