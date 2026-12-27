"""Core security, origin protection, and multi-profile isolation tests."""
import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from bridge import server


def test_get_active_extension_never_falls_back_to_another_account(monkeypatch):
    other = SimpleNamespace(profile_id="other", editor_ready=True, url="https://gemini.google.com/app", last_seen=9)
    selected = SimpleNamespace(profile_id="work", editor_ready=False, url="", last_seen=1)
    monkeypatch.setattr(server.state, "config", {"profiles": {"active": "work"}})
    monkeypatch.setattr(server.state, "extensions", {"other": other})
    assert server.state.get_active_extension() is None
    server.state.extensions["work"] = selected
    assert server.state.get_active_extension() is selected


def test_busy_account_switch_and_untrusted_browser_origins_blocked(monkeypatch):
    config = {"port": 18765, "profiles": {"active": "default", "items": {"default": {}, "work": {}}}}
    monkeypatch.setattr(server.state, "config", config)
    monkeypatch.setattr(server.state, "turn_lock", SimpleNamespace(locked=lambda: True))
    with TestClient(server.app) as client:
        # Busy turn_lock blocks profile switch with 409
        r = client.post("/api/profiles/switch", json={"id": "work", "launch": False})
        assert r.status_code == 409
        assert config["profiles"]["active"] == "default"

        # Untrusted Origin blocked with 403 on /api/*
        r = client.post(
            "/api/profiles/switch",
            headers={"origin": "https://untrusted.example"},
            json={"id": "work", "launch": False},
        )
        assert r.status_code == 403

        # Trusted Companion UI origin passes Origin check (hits 409 due to turn_lock)
        r = client.post(
            "/api/profiles/switch",
            headers={"origin": "http://127.0.0.1:18765"},
            json={"id": "work", "launch": False},
        )
        assert r.status_code == 409

        # Untrusted Origin blocked on /ws/companion
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/ws/companion", headers={"origin": "https://untrusted.example"}):
                pass


def test_profile_switch_resets_session_metrics(monkeypatch, tmp_path):
    config = {"port": 18765, "profiles": {"active": "default", "items": {"default": {}, "work": {}}}}
    monkeypatch.setattr(server.state, "config", config)
    monkeypatch.setattr(server.state, "turn_lock", asyncio.Lock())
    monkeypatch.setattr(server, "PROFILES_DIR", tmp_path)
    monkeypatch.setattr(server, "save_config", lambda cfg: None)
    monkeypatch.setattr(server.state, "broadcast_companion", AsyncMock())
    server.state.session = server.SessionMetrics()
    server.state.session.pending_handoff_brief = "sensitive brief from default"
    server.state.session.last_failed_prompt = "secret prompt"
    server.state.session.turn_count = 5

    with TestClient(server.app) as client:
        r = client.post("/api/profiles/switch", json={"id": "work", "launch": False})
        assert r.status_code == 200
        assert config["profiles"]["active"] == "work"
        assert server.state.session.pending_handoff_brief == ""
        assert server.state.session.last_failed_prompt == ""
        assert server.state.session.turn_count == 0


def test_failed_new_chat_stops_before_sending_prompt(monkeypatch):
    ext = SimpleNamespace(profile_id="work", editor_ready=True, url="https://gemini.google.com/app", last_seen=1)
    monkeypatch.setattr(server.state, "config", {"profiles": {"active": "work"}})
    monkeypatch.setattr(server.state, "extensions", {"work": ext})
    monkeypatch.setattr(server.state, "turn_lock", asyncio.Lock())
    sender = AsyncMock(return_value={"type": "NEW_CHAT_DONE", "ok": False, "error": "New chat button not found."})
    monkeypatch.setattr(server.state, "send_ext_request", sender)
    called_execute = []

    async def fake_execute(*_args, **_kwargs):
        called_execute.append(True)
        yield {"kind": "done"}

    monkeypatch.setattr(server, "execute_web_turn", fake_execute)
    body = {"contents": [{"role": "user", "parts": [{"text": "/new hello"}]}]}

    async def collect():
        return [x async for x in server.stream_turn_chunks(body, "gemini-web")]

    chunks = asyncio.run(collect())
    assert any("Failed to open new chat" in str(c) for c in chunks)
    assert sender.await_count == 1
    assert called_execute == []


def test_cors_allow_origins_follow_startup_configured_port(tmp_path):
    (tmp_path / "config.json").write_text(json.dumps({"port": 20000}), encoding="utf-8")
    env = os.environ.copy()
    env["GEMINI_BRIDGE_ROOT"] = str(tmp_path)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
    code = (
        "from fastapi.testclient import TestClient\n"
        "from bridge.server import app\n"
        "c=TestClient(app)\n"
        "for o in ('http://127.0.0.1:20000','http://127.0.0.1:18765'):\n"
        "    r=c.get('/api/health', headers={'Origin':o})\n"
        "    print(r.status_code, r.headers.get('access-control-allow-origin'))\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True
    ).stdout
    assert "200 http://127.0.0.1:20000" in out
    assert "403 None" in out


def test_media_store_follows_startup_configured_port(tmp_path):
    (tmp_path / "config.json").write_text(json.dumps({"port": 20000}), encoding="utf-8")
    env = os.environ.copy()
    env["GEMINI_BRIDGE_ROOT"] = str(tmp_path)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
    code = "from bridge.server import state; print(state.media_store.base_http_url)"
    out = subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True
    ).stdout.strip()
    assert out == "http://127.0.0.1:20000"


def test_small_final_text_reflow_is_reconciled_by_server(monkeypatch):
    ext = SimpleNamespace(
        profile_id="default",
        editor_ready=True,
        url="https://gemini.google.com/app",
        last_seen=1,
        active_model="Neon",
        ws=SimpleNamespace(send_text=AsyncMock()),
    )
    monkeypatch.setattr(server.state, "config", {"profiles": {"active": "default"}, "stream": {"turn_timeout_s": 10}})
    monkeypatch.setattr(server.state, "broadcast_companion", AsyncMock())
    monkeypatch.setattr(server.state, "record_usage_event", lambda **_kw: None)

    async def fake_send_text(raw):
        msg = json.loads(raw)
        tid = msg["turnId"]
        q = server.state.active_turn_queues[tid]
        await q.put({"type": "STREAM_DELTA", "turnId": tid, "delta": "abc"})
        # Length diff is 5 (<= 8), previously bypassed server fallback
        await q.put({"type": "TURN_DONE", "turnId": tid, "finalText": "abd**e**", "toolCards": 0})

    ext.ws.send_text = fake_send_text

    async def collect():
        return [
            ev
            async for ev in server.execute_web_turn(
                ext, prompt_text="hi", images=[], apply_prefix=False, count_in_session=False
            )
        ]

    events = asyncio.run(collect())
    deltas = [e["text"] for e in events if e["kind"] == "delta"]
    assert deltas == ["abc", "d**e**"]


def test_handoff_aborts_cleanly_when_new_chat_fails(tmp_path, monkeypatch):
    ext = SimpleNamespace(
        profile_id="default",
        editor_ready=True,
        url="https://gemini.google.com/app/oldconv1234",
        last_seen=1,
        active_model="Neon",
    )
    monkeypatch.setattr(server, "HANDOFFS_DIR", tmp_path / "handoffs")
    (tmp_path / "handoffs").mkdir()
    monkeypatch.setattr(server.state, "broadcast_companion", AsyncMock())
    monkeypatch.setattr(
        server.state,
        "send_ext_request",
        AsyncMock(side_effect=[
            {"type": "CONVERSATION_EXTRACTED", "ok": True, "url": ext.url, "title": "Old", "messages": []},
            {"type": "NEW_CHAT_DONE", "ok": False, "error": "page busy"},
            {"type": "NEW_CHAT_DONE", "ok": False, "error": "page busy"},
        ]),
    )

    async def fake_exec(*_a, **_kw):
        yield {"kind": "delta", "text": "Summary OK"}
        yield {"kind": "done", "final_text": "Summary OK"}

    monkeypatch.setattr(server, "execute_web_turn", fake_exec)
    ok, err, path = asyncio.run(server.perform_handoff(ext))
    assert ok is False
    assert "无法切换到全新空白对话" in err
    assert Path(path).exists()


def test_stream_core_exec_turn_works_when_bridge_server_not_in_sys_modules(monkeypatch):
    """Regression test: running `python bridge/server.py` (__main__) must never break stream_core."""
    from bridge.srv import stream_core, stream_guarded

    monkeypatch.delitem(sys.modules, "bridge.server", raising=False)
    fn1 = stream_core._get_exec_turn(server.state)
    fn2 = stream_guarded._get_exec_turn(server.state)
    assert callable(fn1) and callable(fn2)


def test_sse_clients_do_not_buffer_iter_bytes_with_fixed_chunk_size():
    """Regression test: httpx iter_bytes(chunk_size=N) buffers <N trailing bytes and traps approval SSE frames."""
    root = Path(__file__).resolve().parents[1]
    for rel in ("bridge/tui/stream_worker.py", "bridge/cli_classic.py"):
        src = (root / rel).read_text(encoding="utf-8")
        assert "iter_bytes()" in src, f"{rel} should stream SSE with unbuffered iter_bytes()"
        assert "iter_bytes(chunk_size=" not in src, f"{rel} must not pass chunk_size= to iter_bytes()"


def test_turn_timeout_pauses_while_waiting_for_approval(monkeypatch):
    ext = server.ExtensionConnection(
        ws=SimpleNamespace(send_text=AsyncMock()),
        client_id="ext_ap_1",
        profile_id="default",
        url="https://gemini.google.com/app",
        active_model="Neon",
        editor_ready=True,
    )
    monkeypatch.setattr(server.state, "extensions", {"ext_ap_1": ext})
    monkeypatch.setattr(server.state, "config", {"profiles": {"active": "default"}, "stream": {"turn_timeout_s": 0.1}})
    monkeypatch.setattr(server.state, "broadcast_companion", AsyncMock())
    monkeypatch.setattr(server.state, "record_usage_event", lambda **_kw: None)

    async def fake_send_text(raw):
        msg = json.loads(raw)
        tid = msg["turnId"]
        q = server.state.active_turn_queues[tid]
        await q.put({"type": "TOOL_EVENT", "turnId": tid, "toolId": "t1", "status": "pending_approval", "toolName": "file write"})

        async def _approve_later():
            await asyncio.sleep(0.25)
            await q.put({"type": "TOOL_EVENT", "turnId": tid, "toolId": "t1", "status": "done", "toolName": "file write"})
            await q.put({"type": "STREAM_DELTA", "turnId": tid, "delta": "Approved OK"})
            await q.put({"type": "TURN_DONE", "turnId": tid, "finalText": "Approved OK", "toolCards": 1})

        asyncio.create_task(_approve_later())

    ext.ws.send_text = fake_send_text

    async def collect():
        return [ev async for ev in server.execute_web_turn(ext, prompt_text="write", images=[], apply_prefix=False, count_in_session=False)]

    events = asyncio.run(collect())
    assert not any(e["kind"] == "error" for e in events)
    assert any(e["kind"] == "done" and e["final_text"] == "Approved OK" for e in events)


def test_tui_approval_selector_renders_three_selectable_options():
    from bridge import cli as cli_mod
    from bridge.tui.bars import build_approval_bar

    sess = SimpleNamespace(
        cli_mod=cli_mod,
        pending_approval={
            "active": True,
            "toolName": "file write",
            "appName": "Local Shell Mcp",
            "detail": "Main.java",
            "selected_idx": 1,
        },
    )
    frags = build_approval_bar(sess)
    rendered = "".join(t[1] for t in frags)
    assert "file write" in rendered
    assert "1." in rendered and "2." in rendered and "3." in rendered
    assert "❯" in rendered


def test_chip_fallback_event_propagated_and_canned_refusal_detected(monkeypatch):
    from bridge import cli as cli_mod
    from bridge.tui.turn_ui import emit_settlement_and_hints, is_canned_refusal

    assert is_canned_refusal("我只会生成文本，你提出的问题超出了我的程序逻辑范畴。") is True
    assert is_canned_refusal("I can only generate text, which is outside my capabilities.") is True
    assert is_canned_refusal("已经完成代码修改并通过全部测试。") is False

    lines: list[str] = []
    sess = SimpleNamespace(
        cli_mod=cli_mod,
        transcript=SimpleNamespace(append_ansi_lines=lambda s: lines.append(str(s))),
    )
    emit_settlement_and_hints(
        sess, "继续", "我只会生成文本，你提出的问题超出了我的程序逻辑范畴。", 295.6, None, had_error=False, chip_fallback=True
    )
    joined = "\n".join(lines)
    assert "官方兜底拒答" in joined or "fallback detected" in joined
    assert "任务未完成" in joined or "Incomplete" in joined

    ext = server.ExtensionConnection(
        ws=SimpleNamespace(send_text=AsyncMock()),
        client_id="ext_chip_1",
        profile_id="default",
        url="https://gemini.google.com/app",
        active_model="Neon",
        editor_ready=True,
    )
    monkeypatch.setattr(server.state, "extensions", {"ext_chip_1": ext})
    monkeypatch.setattr(server.state, "config", {"profiles": {"active": "default"}, "stream": {"turn_timeout_s": 5}})
    monkeypatch.setattr(server.state, "broadcast_companion", AsyncMock())
    monkeypatch.setattr(server.state, "record_usage_event", lambda **_kw: None)

    async def fake_send_text(raw):
        tid = json.loads(raw)["turnId"]
        q = server.state.active_turn_queues[tid]
        await q.put({"type": "TURN_STAGE", "turnId": tid, "stage": "chip_fallback", "detail": "timeout"})
        await q.put({"type": "TURN_DONE", "turnId": tid, "finalText": "ok", "toolCards": 0})

    ext.ws.send_text = fake_send_text

    async def collect():
        return [ev async for ev in server.execute_web_turn(ext, prompt_text="go", images=[], apply_prefix=True, count_in_session=False)]

    events = asyncio.run(collect())
    assert any(e["kind"] == "bridge_notice" and e["event"]["stage"] == "chip_fallback" for e in events)


def test_wait_dom_sync_idle_waits_for_inflight_startup_sync():
    from bridge.srv.ws_sync import _run_dom_sync, wait_dom_sync_idle

    dummy = SimpleNamespace()
    order: list[str] = []

    async def _run():
        async def _slow_sync():
            await asyncio.sleep(0.08)
            order.append("sync_done")

        t = asyncio.create_task(_run_dom_sync(dummy, _slow_sync()))
        await asyncio.sleep(0.01)
        await wait_dom_sync_idle(dummy, timeout_s=1.0)
        order.append("turn_start")
        await t

    asyncio.run(_run())
    assert order == ["sync_done", "turn_start"]


def test_lsm_restart_and_stop_capture_subprocess_stdio(tmp_path, monkeypatch):
    """Regression test: /mcp restart and /mcp stop must isolate stdio to files (no TUI corruption & no pipe EOF hang)."""
    from rich.console import Console
    from bridge.features import lsm_workspace

    lsm_root = tmp_path / "lsm"
    lsm_root.mkdir()
    (lsm_root / "Start-Solo-MCP.ps1").write_text("Write-Output 'ok'\n", encoding="utf-8")
    (lsm_root / "Stop-Solo-MCP.ps1").write_text("Write-Output 'stopped'\n", encoding="utf-8")
    monkeypatch.setenv("LSM_STANDALONE_ROOT", str(lsm_root))

    calls: list[dict] = []

    class FakePopen:
        def __init__(self, args, **kwargs):
            calls.append({"args": args, "kwargs": kwargs})
            self.returncode = 0

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr(lsm_workspace.subprocess, "Popen", FakePopen)
    console = Console(record=True)
    lsm_workspace.handle_lsm_command(tmp_path, "restart", console)
    lsm_workspace.handle_lsm_command(tmp_path, "stop", console)

    assert len(calls) == 2
    for c in calls:
        assert c["kwargs"].get("stdin") is subprocess.DEVNULL
        assert c["kwargs"].get("stdout") not in (None, subprocess.PIPE)
        assert c["kwargs"].get("stderr") not in (None, subprocess.PIPE)
        assert c["kwargs"].get("close_fds") is True


def test_auto_model_never_falsely_displays_high_thinking():
    import threading
    from bridge import cli as cli_mod
    from bridge.srv.ws_extension import _apply_hello_update
    from bridge.tui.bars import build_status_bar

    conn = server.ExtensionConnection(
        ws=SimpleNamespace(),
        client_id="ext_auto_1",
        profile_id="default",
        thinking_level="high",
    )
    dummy_state = SimpleNamespace(
        config={"thinking_level": "high"},
        session=server.SessionMetrics(),
    )
    _apply_hello_update(dummy_state, conn, {"activeModel": "自动", "thinkingLevel": ""})
    assert conn.active_model == "自动"
    assert conn.thinking_level == "", "empty thinkingLevel from page must clear stale 'high'"

    sess = SimpleNamespace(
        cli_mod=cli_mod,
        state_lock=threading.Lock(),
        state_cache={
            "data": {
                "ok": True,
                "extension_connected": True,
                "extension": {"active_model": "自动", "chat_mode": "Chat", "thinking_level": ""},
                "config": {"permission_mode": "ask", "thinking_level": "high"},
                "session": {"turn_count": 5, "context_pct": 10},
                "usage": {},
            }
        },
        mcp_status={},
        toast_state={"text": "", "until": 0.0},
        transcript=SimpleNamespace(follow_bottom=True),
        is_busy=lambda: False,
    )
    rendered = "".join(t[1] for t in build_status_bar(sess))
    assert "Gemini Auto" in rendered
    assert "思考:高" not in rendered
    assert "思考:自动" in rendered
