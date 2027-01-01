"""Tests for MCP master switch, strict manual mode, web @-probe, crawler 401 guard, and Task context accounting."""

from __future__ import annotations

import asyncio
import json
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock

from bridge import server
from bridge.srv import mcp_health


def _write_session(lsm_root, *, pid: int, port: int = 55123, provider: str = "tailscale", workspace_root: str = ""):
    rt = lsm_root / "runtime"
    rt.mkdir(parents=True, exist_ok=True)
    (rt / "session.json").write_text(
        json.dumps(
            {
                "lsm_pid": pid,
                "local_url": f"http://127.0.0.1:{port}",
                "mcp_url": "https://example.ts.net/mcp",
                "tunnel_provider": provider,
                "workspace_root": workspace_root or str(lsm_root),
            }
        ),
        encoding="utf-8",
    )


def test_task_mode_context_accounts_for_lsm_tool_calls_and_thought_steps(tmp_path, monkeypatch):
    from bridge.srv.turn_engine import execute_web_turn

    monkeypatch.setenv("LSM_STANDALONE_ROOT", str(tmp_path))
    logs_dir = tmp_path / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    err_log = logs_dir / "lsm.err.log"
    err_log.write_text("INFO: Processing request of type CallToolRequest\n" * 4, encoding="utf-8")

    ext = server.ExtensionConnection(
        ws=SimpleNamespace(send_text=AsyncMock()),
        client_id="ext_task_ctx",
        profile_id="default",
        url="https://gemini.google.com/app/conv_task_ctx",
        active_model="Neon",
        chat_mode="Task",
        editor_ready=True,
    )
    monkeypatch.setattr(server.state, "extensions", {"ext_task_ctx": ext})
    monkeypatch.setattr(
        server.state,
        "config",
        {
            "profiles": {"active": "default", "items": {"default": {}}},
            "stream": {"turn_timeout_s": 5.0, "settle_ms": 50},
            "mcp_prefix": {"mode": "manual"},
        },
    )
    monkeypatch.setattr(server.state, "broadcast_companion", AsyncMock())
    monkeypatch.setattr(server.state, "record_usage_event", lambda *a, **kw: None)
    server.state.session.reset()

    async def _run_turn(lsm_delta: int, steps: int, dom_cards: int):
        async def _feeder():
            for _ in range(30):
                if server.state.active_turn_queues:
                    break
                await asyncio.sleep(0.01)
            q = next(iter(server.state.active_turn_queues.values()))
            if lsm_delta > 0:
                with err_log.open("a", encoding="utf-8") as fh:
                    fh.write("INFO: Processing request of type CallToolRequest\n" * lsm_delta)
            for i in range(steps):
                await q.put({"type": "THOUGHT_DELTA", "delta": f"Step {i}: editing and verifying code\n"})
            await q.put({"type": "TURN_DONE", "finalText": "实验台导出功能已实现并通过门禁。", "toolCards": dom_cards, "url": ext.url})

        ft = asyncio.create_task(_feeder())
        evs = [ev async for ev in execute_web_turn(server.state, ext, "实现导出功能", [], apply_prefix=False)]
        await ft
        return [e for e in evs if e["kind"] == "done"][-1]

    # Case 1: Task mode with 33 LSM CallToolRequests + 24 thought steps + only 1 DOM card
    done1 = asyncio.run(_run_turn(lsm_delta=33, steps=24, dom_cards=1))
    assert done1["tool_cards"] == 33
    assert done1["context_tool_units"] == 66
    assert server.state.session.tool_card_count == 66
    assert server.state.session.live_tool_units == 0
    assert server.state.session.total_est_tokens(2000) > 132000

    # Case 2: Pure cloud Task turn (0 LSM calls, 0 DOM cards, 20 trajectory steps)
    done2 = asyncio.run(_run_turn(lsm_delta=0, steps=20, dom_cards=0))
    assert done2["tool_cards"] == 0, "must NOT falsely mark MCP calls when lsm_delta=0 and dom_cards=0"
    assert done2["context_tool_units"] == 20
    assert server.state.session.tool_card_count == 86


def test_mcp_master_switch_strict_manual_web_probe_and_crawler_401_guard(tmp_path, monkeypatch):
    monkeypatch.setenv("LSM_STANDALONE_ROOT", str(tmp_path))
    cur_pid = os.getpid()
    _write_session(tmp_path, pid=cur_pid)
    logs_dir = tmp_path / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    # 1) Public scanner GET /mcp 401 and historical CallToolRequest must NOT cause false 401 or false warm
    (logs_dir / "lsm.out.log").write_text('INFO: 209.85.238.193:0 - "GET /mcp HTTP/1.1" 401 Unauthorized\n', encoding="utf-8")
    (logs_dir / "lsm.err.log").write_text("INFO: Processing request of type CallToolRequest\n", encoding="utf-8")
    monkeypatch.setattr(mcp_health, "_probe_healthz", lambda _url, _tr, force=False: True)

    ext = server.ExtensionConnection(
        ws=SimpleNamespace(send_text=AsyncMock()),
        client_id="ext_mcp_v2",
        profile_id="default",
        url="https://gemini.google.com/app/conv_v2",
        active_model="Neon",
        editor_ready=True,
    )
    monkeypatch.setattr(server.state, "extensions", {"ext_mcp_v2": ext})
    monkeypatch.setattr(server.state, "turn_lock", asyncio.Lock())
    monkeypatch.setattr(server.state, "broadcast_companion", AsyncMock())
    monkeypatch.setattr(server.state, "record_last_session", lambda *a, **kw: None)
    server.state.session.reset()
    server.state._mcp_tracker = None

    monkeypatch.setattr(
        server.state,
        "config",
        {
            "profiles": {"active": "default", "items": {"default": {}}},
            "permission_mode": "ask",
            "mcp_prefix": {"enabled": True, "mode": "smart", "auto_retry_on_disconnect": True},
        },
    )
    st0 = mcp_health.get_mcp_link_status(server.state)
    assert st0["state"] == "cold", "GET /mcp 401 and stale err log must NOT false-trigger auth_expired or warm"
    assert st0["web_chip_state"] == "unknown"

    # 2) Master switch OFF -> disabled; normal msg allowed, explicit /mcp blocked
    server.state.config["mcp_prefix"]["enabled"] = False
    assert mcp_health.get_mcp_link_status(server.state)["state"] == "disabled"
    assert mcp_health.should_auto_attach_mcp(server.state) == (False, "disabled")
    assert mcp_health.evaluate_mcp_preflight(server.state, explicit_mcp=False)["action"] == "allow"
    pf_off = mcp_health.evaluate_mcp_preflight(server.state, explicit_mcp=True, directive_cmd="mcp")
    assert pf_off["action"] == "block" and pf_off["code"] == "mcp_disabled"

    # 3) Re-enable + record web @ missing -> blocks before wasting Gemini turn
    server.state.config["mcp_prefix"]["enabled"] = True
    mcp_health.record_web_mcp_probe(server.state, available=False, detail="missing")
    assert mcp_health.get_mcp_link_status(server.state)["state"] == "web_missing"
    pf_miss = mcp_health.evaluate_mcp_preflight(server.state, explicit_mcp=True, directive_cmd="mcp")
    assert pf_miss["action"] == "block" and pf_miss["code"] == "mcp_web_missing"

    # 4) Strict manual mode: normal turn never auto-retries with MCP, explicit /mcp turn DOES retry once
    mcp_health.record_web_mcp_probe(server.state, available=True, detail="Local Shell Mcp")
    server.state.config["mcp_prefix"]["mode"] = "manual"
    calls: list[bool] = []

    async def fake_exec(_ext, _prompt, _imgs, **kw):
        calls.append(bool(kw.get("apply_prefix")))
        if len(calls) == 1:
            txt = "Local Shell Mcp 会话刚断连，无法调用。"
            yield {"kind": "delta", "text": txt}
            yield {"kind": "done", "final_text": txt, "tool_cards": 0, "in_tokens": 5, "out_tokens": 10}
        else:
            txt = "重连成功。"
            yield {"kind": "delta", "text": txt}
            yield {"kind": "done", "final_text": txt, "tool_cards": 1, "in_tokens": 5, "out_tokens": 10}

    monkeypatch.setattr(server, "execute_web_turn", fake_exec)

    async def _run_text(txt: str):
        body = {"contents": [{"role": "user", "parts": [{"text": txt}]}]}
        return [ch async for ch in server.stream_turn_chunks(body, "gemini-web")]

    calls.clear()
    asyncio.run(_run_text("普通聊天不打mcp"))
    assert calls == [False], "strict manual mode must NOT auto-retry non-/mcp turns with MCP"

    calls.clear()
    asyncio.run(_run_text("/mcp 帮我看目录"))
    assert calls == [True, True], "explicit /mcp turn in manual mode MUST retry once so the task does not disconnect"


def test_public_tunnel_probe_uses_strict_certifi_direct_fallback_and_2xx_guard(tmp_path, monkeypatch):
    import ssl
    import urllib.request

    # 1) _public_ssl_context keeps strict certificate verification enabled
    ctx = mcp_health._public_ssl_context()
    assert isinstance(ctx, ssl.SSLContext)
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.check_hostname is True

    # 2) _probe_public_tunnel tries direct first, then falls back to proxy opener on error
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    attempts = []

    class _FakeResp:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *a): return False

    class _FakeOpener:
        def __init__(self, idx): self._idx = idx
        def open(self, req, timeout=0):
            attempts.append((self._idx, req.full_url, timeout))
            if self._idx == 0:
                raise OSError("direct blocked")
            return _FakeResp()

    built = []
    def _fake_build_opener(*handlers):
        idx = len(built)
        built.append([type(h).__name__ for h in handlers])
        return _FakeOpener(idx)

    monkeypatch.setattr(urllib.request, "build_opener", _fake_build_opener)
    tr = {"tunnel_cache_ts": 0.0, "tunnel_cache_url": "", "tunnel_cache_ok": None}
    assert mcp_health._probe_public_tunnel("https://demo.ts.net/mcp", tr, force=True) is True
    assert len(attempts) == 2
    assert "ProxyHandler" in built[0] and "HTTPSHandler" in built[0]
    assert "ProxyHandler" not in built[1] and "HTTPSHandler" in built[1]
    assert attempts[0][1] == "https://demo.ts.net/healthz"

    # 3) Recent real POST /mcp 200 overrides transient passive tunnel_ok=False, while force_probe=True respects failure
    monkeypatch.setenv("LSM_STANDALONE_ROOT", str(tmp_path))
    cur_pid = os.getpid()
    _write_session(tmp_path, pid=cur_pid)
    logs_dir = tmp_path / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    (logs_dir / "lsm.out.log").write_text('INFO: 209.85.238.193:0 - "POST /mcp HTTP/1.1" 200 OK\n', encoding="utf-8")
    monkeypatch.setattr(mcp_health, "_probe_healthz", lambda _url, _tr, force=False: True)
    monkeypatch.setattr(mcp_health, "_probe_public_tunnel", lambda _url, _tr, force=False: False)

    server.state._mcp_tracker = None
    monkeypatch.setattr(
        server.state,
        "config",
        {"profiles": {"active": "default", "items": {"default": {}}}, "mcp_prefix": {"enabled": True, "mode": "smart"}},
    )
    st_passive = mcp_health.get_mcp_link_status(server.state, probe_http=True, force_probe=False)
    assert st_passive["state"] != "offline", "recent POST /mcp 200 must prevent false tunnel_unreachable on passive poll"
    assert st_passive["checks"]["tunnel_auth"]["ok"] is True

    st_forced = mcp_health.get_mcp_link_status(server.state, probe_http=True, force_probe=True)
    assert st_forced["state"] == "offline" and st_forced["reason"] == "tunnel_unreachable"


def test_truth_tiered_mcp_state_heartbeat_isolation_and_first_turn_handoff_guard(tmp_path, monkeypatch):
    import time
    from bridge.srv.turn_engine import _resolve_prefix_decision
    from bridge.srv.ws_extension import _apply_hello_update

    # 1) New Chinese disconnect phrasing is detected
    msg = "Local Shell Mcp 这一轮仍然没有接入到会话里（工具列表里看不到本地 Shell 连接），所以我还是无法访问 E:\\door。"
    assert mcp_health.is_mcp_disconnect_reply(msg, 0) is True

    # 2) Repeated protocol-level 404/401 handshakes in lsm.out.log NEVER false-alarm auth_expired
    monkeypatch.setenv("LSM_STANDALONE_ROOT", str(tmp_path))
    cur_pid = os.getpid()
    _write_session(tmp_path, pid=cur_pid)
    logs_dir = tmp_path / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    out_log = logs_dir / "lsm.out.log"
    out_log.write_text(
        'INFO: 192.178.21.8:0 - "POST /mcp HTTP/1.1" 404 Not Found\n'
        'INFO: 192.178.21.7:0 - "POST /mcp HTTP/1.1" 401 Unauthorized\n'
        'INFO: 192.178.21.7:0 - "POST /mcp HTTP/1.1" 401 Unauthorized\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(mcp_health, "_probe_healthz", lambda _url, _tr, force=False: True)
    server.state._mcp_tracker = None
    monkeypatch.setattr(server.state, "turn_lock", asyncio.Lock())
    monkeypatch.setattr(
        server.state,
        "config",
        {
            "profiles": {"active": "default", "items": {"default": {}}},
            "permission_mode": "ask",
            "mcp_prefix": {"enabled": True, "mode": "first_turn"},
            "context_guard": {"auto_handoff": True, "auto_handoff_threshold_pct": 60, "hard_warn_tokens": 250000},
        },
    )
    st_proto = mcp_health.get_mcp_link_status(server.state)
    assert st_proto["state"] == "cold", "protocol 401 handshakes in lsm.out.log must NEVER false-alarm auth_expired"

    # 2b) Legacy first_turn mode behaves like smart when LSM is configured, even on resumed chat (turn_count=8)
    server.state.session.turn_count = 8
    apply_p, wake_reason = _resolve_prefix_decision(server.state, None)
    assert apply_p is True and wake_reason, "legacy first_turn must auto-attach MCP when resumed session is cold"

    # 3) During an active turn with real POST /mcp 200 traffic, MCP reports live warm (●MCP可用) and count_lsm_tool_calls reads out_log
    out_log.write_text('INFO: 192.178.21.7:0 - "POST /mcp HTTP/1.1" 200 OK\n' * 10, encoding="utf-8")
    os.utime(out_log, (time.time() + 2, time.time() + 2))
    assert mcp_health.count_lsm_tool_calls() == 8  # 10 POST /mcp 200 minus 2 handshake calls

    async def _check_busy_states():
        async with server.state.turn_lock:
            st_live = mcp_health.get_mcp_link_status(server.state)
            assert st_live["state"] == "warm" and st_live["reason"] == "active_mcp_2xx"

            # 4) Heartbeat while turn_lock is held must NEVER double-count turn_count
            ext_hb = server.ExtensionConnection(
                ws=SimpleNamespace(send_text=AsyncMock()),
                client_id="ext_hb",
                profile_id="default",
                url="https://gemini.google.com/app",
                editor_ready=True,
            )
            server.state.session.reset()
            _apply_hello_update(
                server.state,
                ext_hb,
                {"url": "https://gemini.google.com/app/new123456", "userTurns": 1, "contextStats": {"turns": 1, "estInTokens": 500}},
            )
            assert server.state.session.turn_count == 0, "mid-turn heartbeat must NOT increment settled turn_count"

    asyncio.run(_check_busy_states())

    # 5) Auto-handoff guard: turn_count == 1 at 65% (<95%) must NOT hijack Turn 1 into a new window
    ext_ho = server.ExtensionConnection(
        ws=SimpleNamespace(send_text=AsyncMock()),
        client_id="ext_ho",
        profile_id="default",
        url="https://gemini.google.com/app/conv_ho_1",
        active_model="Neon",
        chat_mode="Task",
        editor_ready=True,
    )
    monkeypatch.setattr(server.state, "extensions", {"ext_ho": ext_ho})
    monkeypatch.setattr(server.state, "broadcast_companion", AsyncMock())
    monkeypatch.setattr(server.state, "record_last_session", lambda *a, **kw: None)
    server.state.session.reset()
    server.state.session.turn_count = 1
    server.state.session.est_output_tokens = 165000  # 66% of 250K
    handoff_called = []

    async def fake_handoff(*_a, **_kw):
        handoff_called.append(True)
        return True, "brief", str(tmp_path / "h.md")

    async def fake_exec_ok(_ext, _prompt, _imgs, **kw):
        yield {"kind": "delta", "text": "ok"}
        yield {"kind": "done", "final_text": "ok", "tool_cards": 1, "in_tokens": 10, "out_tokens": 10}

    from bridge.srv import stream_core
    monkeypatch.setattr(stream_core, "perform_handoff", fake_handoff)
    monkeypatch.setattr(server, "execute_web_turn", fake_exec_ok)

    async def _run_msg():
        return [c async for c in server.stream_turn_chunks({"contents": [{"role": "user", "parts": [{"text": "继续"}]}]}, "gemini-web")]

    asyncio.run(_run_msg())
    assert handoff_called == [], "auto_handoff must NOT prematurely hijack a 1-turn conversation below 95%"


def test_restore_new_chat_preferences_restores_task_mode_and_hello_guards_task():
    from types import SimpleNamespace
    from bridge.srv.handoff import restore_new_chat_preferences
    from bridge.srv.ws_extension import _apply_hello_update

    calls: list[dict] = []

    class FakeState:
        def __init__(self):
            self.config = {"gemini_mode": "task", "preferred_model": "Neon", "thinking_level": "high"}
            self.turn_lock = asyncio.Lock()
            self.session = server.SessionMetrics()

        async def send_ext_request(self, _ext, payload, timeout_s=8.0):
            calls.append(dict(payload))
            if payload.get("type") == "SWITCH_CHAT_MODE":
                return {"type": "CHAT_MODE_RESULT", "ok": True, "chatMode": "Task"}
            if payload.get("type") == "SWITCH_MODEL":
                return {"type": "MODELS_LIST", "ok": True, "switched": True, "activeModel": "Neon"}
            return {"ok": True}

    st = FakeState()
    ext = SimpleNamespace(
        client_id="ext_task_1", version="1.3.27-bridge", profile_id="default", tab_id=1,
        url="https://gemini.google.com/app", active_model="Helium", thinking_level="",
        chat_mode="Chat", available_models=[], available_thinking_levels=[],
        aa_stats={}, editor_ready=True, page_healthy=True, page_issue="",
        page_issue_detail="", capabilities={},
    )

    asyncio.run(restore_new_chat_preferences(st, ext, fallback_think="high"))
    assert [c["type"] for c in calls] == ["SWITCH_CHAT_MODE", "SWITCH_MODEL"]
    assert calls[0]["target"] == "task"
    assert ext.chat_mode == "Task"
    assert ext.active_model == "Neon"

    # HELLO with stale chatMode="Chat" must NOT downgrade Task while on /app/<id> or while turn_lock is locked
    ext.url = "https://gemini.google.com/app/conv_task_99"
    _apply_hello_update(st, ext, {"url": "https://gemini.google.com/app/conv_task_99", "chatMode": "Chat"})
    assert ext.chat_mode == "Task"

    async def _check_busy_guard():
        ext.url = "https://gemini.google.com/app"
        async with st.turn_lock:
            _apply_hello_update(st, ext, {"url": "https://gemini.google.com/app", "chatMode": "Chat"})
        assert ext.chat_mode == "Task"

    asyncio.run(_check_busy_guard())


def test_tui_rolling_thought_window_and_combined_lsm_detail():
    from bridge.tui.turn_ui import format_lsm_busy_detail, render_thought_milestone_lines

    steps = ["Local Shell Mcp", "Gemini 说", "Gemini said"] + [f"步骤 {i}" for i in range(1, 21)]
    lines = render_thought_milestone_lines(
        steps, is_light=False, is_en=False, truncate_fn=lambda s, _n: s, max_visible=12
    )
    assert len(lines) == 13, "1 collapse header + latest 12 steps"
    assert "已折叠前面 8 步" in lines[0]
    assert "步骤 9" in lines[1]
    assert "步骤 20" in lines[-1]
    assert not any("Local Shell Mcp" in ln or "Gemini 说" in ln for ln in lines)

    assert format_lsm_busy_detail(32, "在主入口引入背包管理器") == "Local Shell Mcp #32 · 在主入口引入背包管理器"
    assert format_lsm_busy_detail(32, "Local Shell Mcp") == "Local Shell Mcp #32"


def test_context_window_presets_config_and_slash_subcmd(monkeypatch):
    from fastapi.testclient import TestClient
    from bridge.constants import compute_soft_warn_tokens, parse_context_window_tokens
    from bridge.srv import routes_api, slash_handlers

    assert parse_context_window_tokens("250k") == 250000
    assert parse_context_window_tokens("500K") == 500000
    assert parse_context_window_tokens("1m") == 1000000
    assert parse_context_window_tokens("pro") == 500000
    assert parse_context_window_tokens("50k") == 100000
    assert parse_context_window_tokens("2m") == 1000000
    assert parse_context_window_tokens("invalid") is None
    assert compute_soft_warn_tokens(500000) == 240000

    monkeypatch.setattr(routes_api, "save_config", lambda _cfg: None)
    monkeypatch.setattr(slash_handlers, "save_config", lambda _cfg: None)
    monkeypatch.setattr(server.state, "broadcast_companion", AsyncMock())
    monkeypatch.setattr(
        server.state,
        "config",
        {
            "profiles": {"active": "default", "items": {"default": {}}},
            "context_guard": {
                "hard_warn_tokens": 250000,
                "soft_warn_tokens": 120000,
                "auto_handoff": True,
                "auto_handoff_threshold_pct": 60,
                "retain_recent_pct": 15,
            },
        },
    )

    with TestClient(server.app) as client:
        r = client.post("/api/config", json={"context_guard": {"hard_warn_tokens": 500000}})
        assert r.status_code == 200
        body = r.json()
        assert body["session"]["hard_warn_tokens"] == 500000
        assert body["session"]["soft_warn_tokens"] == 240000

    chunk = asyncio.run(slash_handlers.handle_handoff_config_subcmd(server.state, "window 1m", "gemini-web"))
    assert chunk is not None
    txt = chunk["candidates"][0]["content"]["parts"][0]["text"]
    assert "1M" in txt and "600K" in txt
    assert server.state.config["context_guard"]["hard_warn_tokens"] == 1000000
    assert server.state.config["context_guard"]["soft_warn_tokens"] == 480000

    status_chunk = asyncio.run(slash_handlers.handle_handoff_config_subcmd(server.state, "status", "gemini-web"))
    status_txt = status_chunk["candidates"][0]["content"]["parts"][0]["text"]
    assert "1M" in status_txt and "/compact window" in status_txt


def test_multi_cli_shutdown_guard_skips_stop_when_other_cli_alive(tmp_path, monkeypatch):
    from bridge import cli as cli_mod

    sess_file = tmp_path / "cli_sessions.json"
    monkeypatch.setattr(cli_mod, "CLI_SESSIONS_PATH", sess_file)
    alive_pids = {1001, 2002}
    monkeypatch.setattr(cli_mod, "_is_lease_pid_alive", lambda pid, _ct=None: int(pid) in alive_pids)

    cli_mod.register_cli_session(pid=1001, creation_time_100ns=111)
    cli_mod.register_cli_session(pid=2002, creation_time_100ns=222)

    # Closing extra CLI 2002 while 1001 is still alive -> has_others is True
    assert cli_mod.unregister_cli_session_and_has_others(pid=2002) is True
    assert sess_file.exists()

    # Closing last live CLI 1001 -> has_others is False and registry file removed
    assert cli_mod.unregister_cli_session_and_has_others(pid=1001) is False
    assert not sess_file.exists()


def test_probe_healthz_retries_transient_timeout_and_hysteresis(monkeypatch):
    import urllib.request
    from bridge.srv import mcp_health

    calls = {"n": 0, "mode": "flaky_once"}

    class FakeResp:
        status = 200
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False

    class FakeOpener:
        def open(self, req, timeout=1.2):
            calls["n"] += 1
            if calls["mode"] == "flaky_once" and calls["n"] == 1:
                raise TimeoutError("brief loopback stall")
            if calls["mode"] == "always_fail":
                raise TimeoutError("down")
            return FakeResp()

    monkeypatch.setattr(urllib.request, "build_opener", lambda *a, **kw: FakeOpener())
    monkeypatch.setattr(mcp_health.time, "sleep", lambda _s: None)

    tr = {
        "health_cache_ts": 0.0,
        "health_cache_url": "",
        "health_cache_ok": False,
        "health_fail_streak": 0,
    }
    # 1) Transient first-attempt timeout recovers on immediate retry
    assert mcp_health._probe_healthz("http://127.0.0.1:51422", tr, force=True) is True
    assert calls["n"] == 2
    assert tr["health_cache_ok"] is True

    # 2) While previously healthy, one soft-probe miss does not flip offline; second consecutive miss does
    calls["mode"] = "always_fail"
    tr["health_cache_ts"] = 0.0
    assert mcp_health._probe_healthz("http://127.0.0.1:51422", tr, force=False) is True
    tr["health_cache_ts"] = 0.0
    assert mcp_health._probe_healthz("http://127.0.0.1:51422", tr, force=False) is False


def test_media_limit_10_and_persistent_paste_chip_registry(tmp_path):
    from bridge.gemini_sse import parse_img_directives
    from bridge.media_store import MAX_TURN_MEDIA_COUNT
    from bridge.tui.clipboard import PasteManager

    assert MAX_TURN_MEDIA_COUNT == 10

    # 6 PNG images in one turn must all succeed (previously rejected at 5)
    png_1x1 = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc```\x00\x00"
        b"\x00\x04\x00\x01\xf6\x178U\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    img_paths = []
    for i in range(6):
        p = tmp_path / f"shot_{i}.png"
        p.write_bytes(png_1x1)
        img_paths.append(p)

    reg_path = tmp_path / "paste_reg.json"
    pm1 = PasteManager(
        client=None, base_url="http://127.0.0.1:18765", project_root=tmp_path,
        show_toast=lambda *a: None, invalidate=lambda: None, registry_path=reg_path,
    )
    chips = [pm1.register_file_chip(p) for p in img_paths]
    recalled_prompt = " ".join(chips) + " 帮我对比这6张图"
    assert pm1.count_file_chips_in_text(recalled_prompt) == 6

    # Simulate CLI restart: fresh PasteManager restores registry & counter from disk
    pm2 = PasteManager(
        client=None, base_url="http://127.0.0.1:18765", project_root=tmp_path,
        show_toast=lambda *a: None, invalidate=lambda: None, registry_path=reg_path,
    )
    assert pm2.counter == 6
    assert pm2.inspect_chips_in_text(recalled_prompt) == (6, 0)
    expanded = pm2.expand_chips(recalled_prompt)
    cleaned, images, errs = parse_img_directives(expanded)
    assert not errs
    assert len(images) == 6
    assert "帮我对比这6张图" in cleaned

    # Next paste after restart increments cleanly to #7 (no collision with #1..#6)
    p7 = tmp_path / "shot_7.png"
    p7.write_bytes(png_1x1)
    assert pm2.register_file_chip(p7) == "[Image #7]"


def test_handoff_rejects_new_chat_staying_on_old_conv_id(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from bridge.srv.handoff import perform_handoff

    monkeypatch.setattr(server, "HANDOFFS_DIR", tmp_path)
    ext = SimpleNamespace(
        client_id="ext_ho_guard", profile_id="default",
        url="https://gemini.google.com/app/oldconv999",
        active_model="Neon", thinking_level="", chat_mode="Task",
    )
    server.state.session.reset()
    server.state.session.turn_count = 13

    async def fake_send_req(_ext, payload, timeout_s=15.0):
        if payload.get("type") == "EXTRACT_CONVERSATION":
            return {"ok": True, "url": ext.url, "conversationId": "oldconv999", "title": "Old", "messages": [{"role": "user", "text": "hi"}]}
        if payload.get("type") == "NEW_CHAT":
            return {"type": "NEW_CHAT_DONE", "ok": True, "url": "https://gemini.google.com/app/oldconv999"}
        return {"ok": True}

    async def fake_exec(_ext, _prompt, _imgs, **_kw):
        yield {"kind": "done", "final_text": "压缩摘要"}

    monkeypatch.setattr(server.state, "send_ext_request", fake_send_req)
    ok, msg, _path = asyncio.run(perform_handoff(server.state, ext, fake_exec))
    assert ok is False
    assert "oldconv999" in msg


def test_paste_dedup_guard_and_multi_file_batch_paste(tmp_path, monkeypatch):
    from prompt_toolkit.buffer import Buffer
    from bridge.tui import clipboard as clip_mod

    toasts: list[str] = []
    pm = clip_mod.PasteManager(
        client=None, base_url="http://127.0.0.1:18765", project_root=tmp_path,
        show_toast=lambda m, _d=2.0: toasts.append(m), invalidate=lambda: None,
        registry_path=tmp_path / "reg.json",
    )
    buf = Buffer()
    img_a = b"\x89PNG\r\n\x1a\n" + b"A" * 64
    img_b = b"\x89PNG\r\n\x1a\n" + b"B" * 64

    monkeypatch.setattr(clip_mod, "clipboard_get_image_items", lambda: [(img_a, ".png", "a.png")])
    pm.paste_into_composer(buf)
    assert "[Image #1]" in buf.text

    # Pasting identical bytes a second time is blocked with duplicate warning
    pm.paste_into_composer(buf)
    assert "[Image #2]" not in buf.text
    assert any("完全相同" in t for t in toasts)

    # Multi-file paste skips duplicate img_a and attaches distinct img_b
    monkeypatch.setattr(clip_mod, "clipboard_get_image_items", lambda: [(img_a, ".png", "a.png"), (img_b, ".png", "b.png")])
    pm.paste_into_composer(buf)
    assert "[Image #2]" in buf.text
    assert "[Image #3]" not in buf.text
