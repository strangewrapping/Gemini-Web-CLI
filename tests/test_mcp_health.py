"""Tests for live Local Shell MCP health monitoring, smart auto-wake, and disconnect auto-retry."""

from __future__ import annotations

import asyncio
import json
import os
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from bridge import cli as cli_mod
from bridge import server
from bridge.srv import mcp_health
from bridge.tui.bars import build_status_bar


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


def test_mcp_link_status_transitions_cold_warm_restarted_idle_and_offline(tmp_path, monkeypatch):
    monkeypatch.setenv("LSM_STANDALONE_ROOT", str(tmp_path))
    cur_pid = os.getpid()
    _write_session(tmp_path, pid=cur_pid)

    health_ok = {"val": True}
    monkeypatch.setattr(mcp_health, "_probe_healthz", lambda _url, _tr, force=False: health_ok["val"])

    dummy = SimpleNamespace(
        config={"permission_mode": "ask", "mcp_prefix": {"mode": "smart", "smart_idle_ttl_s": 60}},
        resolve_prefix_settings=lambda: dummy.config["mcp_prefix"],
    )

    # 1) Fresh session -> cold (session_cold) -> smart auto-attaches
    st1 = mcp_health.get_mcp_link_status(dummy)
    assert st1["state"] == "cold" and st1["reason"] == "session_cold"
    assert mcp_health.should_auto_attach_mcp(dummy) == (True, "session_cold")

    # 2) After successful tool/handshake -> warm -> smart skips @chip
    mcp_health.mark_mcp_warm(dummy, pid=cur_pid)
    st2 = mcp_health.get_mcp_link_status(dummy)
    assert st2["state"] == "warm"
    assert mcp_health.should_auto_attach_mcp(dummy) == (False, "warm")

    # 3) LSM restarted (PID changed) -> cold (lsm_restarted) -> smart auto-attaches once
    other_pid = cur_pid + 999999
    _write_session(tmp_path, pid=other_pid)
    monkeypatch.setattr(mcp_health, "_is_pid_alive", lambda p: p == other_pid)
    st3 = mcp_health.get_mcp_link_status(dummy)
    assert st3["state"] == "cold" and st3["reason"] == "lsm_restarted"
    assert mcp_health.should_auto_attach_mcp(dummy) == (True, "lsm_restarted")

    # 4) Readonly mode never auto-attaches MCP
    dummy.config["permission_mode"] = "readonly"
    assert mcp_health.should_auto_attach_mcp(dummy) == (False, "readonly")
    dummy.config["permission_mode"] = "ask"

    # 5) Idle timeout transitions warm -> cold
    mcp_health.mark_mcp_warm(dummy, pid=other_pid)
    dummy._mcp_tracker["last_warm_ts"] -= 120.0
    st4 = mcp_health.get_mcp_link_status(dummy)
    assert st4["state"] == "cold" and st4["reason"] == "idle_timeout"

    # 6) /healthz failure -> offline -> never auto-attaches
    health_ok["val"] = False
    st5 = mcp_health.get_mcp_link_status(dummy)
    assert st5["state"] == "offline" and st5["reason"] == "healthz_failed"
    assert mcp_health.should_auto_attach_mcp(dummy) == (False, "offline")


def test_mcp_disconnect_detection_and_auto_retry_once(tmp_path, monkeypatch):
    assert mcp_health.is_mcp_disconnect_reply("Local Shell Mcp 会话目前处于断开/终止状态，我这边无法直接调用。", 0) is True
    assert mcp_health.is_mcp_disconnect_reply("这次 Local Shell Mcp 会话刚断连（MCP session with server terminated）", 0) is True
    assert mcp_health.is_mcp_disconnect_reply("Local Shell Mcp 当前返回 401 Unauthorized，鉴权状态未就绪。", 0) is True
    assert mcp_health.is_mcp_disconnect_reply("Local Shell Mcp 会话目前处于断开/终止状态", 1) is False
    assert mcp_health.is_mcp_disconnect_reply("已完成 Docker 部署配置并通过全部检查。", 0) is False

    monkeypatch.setenv("LSM_STANDALONE_ROOT", str(tmp_path))
    cur_pid = os.getpid()
    _write_session(tmp_path, pid=cur_pid)
    monkeypatch.setattr(mcp_health, "_probe_healthz", lambda _url, _tr, force=False: True)

    ext = server.ExtensionConnection(
        ws=SimpleNamespace(send_text=AsyncMock()),
        client_id="ext_mcp_retry",
        profile_id="default",
        url="https://gemini.google.com/app/conv999",
        active_model="Neon",
        editor_ready=True,
    )
    monkeypatch.setattr(server.state, "extensions", {"ext_mcp_retry": ext})
    monkeypatch.setattr(
        server.state,
        "config",
        {
            "profiles": {"active": "default", "items": {"default": {}}},
            "permission_mode": "ask",
            "mcp_prefix": {"mode": "smart", "auto_retry_on_disconnect": True},
        },
    )
    monkeypatch.setattr(server.state, "turn_lock", asyncio.Lock())
    monkeypatch.setattr(server.state, "broadcast_companion", AsyncMock())
    monkeypatch.setattr(server.state, "record_last_session", lambda *a, **kw: None)
    server.state._mcp_tracker = None

    calls: list[bool] = []

    async def fake_exec(_ext, _prompt, _imgs, **kw):
        calls.append(bool(kw.get("apply_prefix")))
        if len(calls) == 1:
            txt = "这次 Local Shell Mcp 会话刚断连（MCP session with server terminated），无法修改。"
            yield {"kind": "delta", "text": txt}
            yield {"kind": "done", "final_text": txt, "tool_cards": 0, "in_tokens": 5, "out_tokens": 10}
        else:
            txt = "重连成功，已完成部署。"
            yield {"kind": "delta", "text": txt}
            yield {"kind": "done", "final_text": txt, "tool_cards": 1, "in_tokens": 5, "out_tokens": 12}

    monkeypatch.setattr(server, "execute_web_turn", fake_exec)
    body = {"contents": [{"role": "user", "parts": [{"text": "帮我部署吧"}]}]}

    async def collect():
        return [ch async for ch in server.stream_turn_chunks(body, "gemini-web")]

    chunks = asyncio.run(collect())
    assert calls == [True, True], "smart auto-wake hitting stale session must still auto-retry once with apply_prefix=True"
    assert any(
        isinstance(c.get("bridgeEvent"), dict) and c["bridgeEvent"].get("stage") == "mcp_auto_retry"
        for c in chunks
    )
    assert mcp_health.get_mcp_link_status(server.state)["state"] == "warm"


def test_tui_status_bar_renders_live_mcp_states_and_api_endpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("LSM_STANDALONE_ROOT", str(tmp_path))
    _write_session(tmp_path, pid=os.getpid())
    monkeypatch.setattr(mcp_health, "_probe_healthz", lambda _url, _tr, force=False: True)

    with TestClient(server.app) as client:
        r = client.get("/api/mcp/status")
        assert r.status_code == 200
        data = r.json()
        assert data["ok"] is True
        assert data["mcp"]["state"] in {"warm", "cold"}

    for state_name, expected in (
        ("warm", "●MCP热连"),
        ("cold", "●MCP待唤醒"),
        ("auth_expired", "●MCP需重授权"),
        ("offline", "●MCP离线"),
    ):
        sess = SimpleNamespace(
            cli_mod=cli_mod,
            state_lock=threading.Lock(),
            state_cache={
                "data": {
                    "ok": True,
                    "extension_connected": True,
                    "extension": {"active_model": "Neon", "chat_mode": "Chat", "thinking_level": "high"},
                    "config": {"permission_mode": "ask"},
                    "session": {"turn_count": 3, "context_pct": 12},
                    "usage": {},
                }
            },
            mcp_status={"state": state_name},
            toast_state={"text": "", "until": 0.0},
            transcript=SimpleNamespace(follow_bottom=True),
            is_busy=lambda: False,
        )
        rendered = "".join(t[1] for t in build_status_bar(sess))
        assert expected in rendered


def test_mcp_401_access_log_sets_auth_expired_and_skips_futile_retry(tmp_path, monkeypatch):
    monkeypatch.setenv("LSM_STANDALONE_ROOT", str(tmp_path))
    cur_pid = os.getpid()
    _write_session(tmp_path, pid=cur_pid)
    logs_dir = tmp_path / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    out_log = logs_dir / "lsm.out.log"
    out_log.write_text(
        'INFO:     192.178.21.8:0 - "POST /mcp HTTP/1.1" 404 Not Found\n'
        'INFO:     192.178.21.7:0 - "POST /mcp HTTP/1.1" 401 Unauthorized\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(mcp_health, "_probe_healthz", lambda _url, _tr, force=False: True)

    ext = server.ExtensionConnection(
        ws=SimpleNamespace(send_text=AsyncMock()),
        client_id="ext_mcp_401",
        profile_id="default",
        url="https://gemini.google.com/app/conv401",
        active_model="Neon",
        editor_ready=True,
    )
    monkeypatch.setattr(server.state, "extensions", {"ext_mcp_401": ext})
    monkeypatch.setattr(
        server.state,
        "config",
        {
            "profiles": {"active": "default", "items": {"default": {}}},
            "permission_mode": "ask",
            "mcp_prefix": {"mode": "smart", "auto_retry_on_disconnect": True},
        },
    )
    monkeypatch.setattr(server.state, "turn_lock", asyncio.Lock())
    monkeypatch.setattr(server.state, "broadcast_companion", AsyncMock())
    monkeypatch.setattr(server.state, "record_last_session", lambda *a, **kw: None)
    server.state._mcp_tracker = None

    st = mcp_health.get_mcp_link_status(server.state)
    assert st["state"] == "auth_expired" and st["reason"] == "oauth_401"

    calls: list[bool] = []

    async def fake_exec(_ext, _prompt, _imgs, **kw):
        calls.append(bool(kw.get("apply_prefix")))
        txt = "Local Shell Mcp 会话刚断连（MCP session with server terminated）。"
        yield {"kind": "delta", "text": txt}
        yield {"kind": "done", "final_text": txt, "tool_cards": 0, "in_tokens": 5, "out_tokens": 10}

    monkeypatch.setattr(server, "execute_web_turn", fake_exec)
    body = {"contents": [{"role": "user", "parts": [{"text": "继续"}]}]}

    async def collect(req_body):
        return [ch async for ch in server.stream_turn_chunks(req_body, "gemini-web")]

    # 1) Pre-known 401 in lsm.out.log must be blocked at preflight (0 wasted Gemini turns!)
    chunks = asyncio.run(collect(body))
    assert len(calls) == 0, "preflight red-light must block BEFORE sending to Gemini when 401 is already active"
    assert any(
        isinstance(c.get("bridgeError"), dict) and c["bridgeError"].get("code") == "mcp_auth_expired"
        for c in chunks
    )

    # 2) /raw bypasses MCP preflight cleanly
    raw_chunks = asyncio.run(collect({"contents": [{"role": "user", "parts": [{"text": "/raw 纯聊天"}]}]}))
    assert len(calls) == 1 and not any(c.get("bridgeError") for c in raw_chunks)

    # 3) Mid-turn 401 (log was healthy before send, Gemini reports 401) must mark auth_expired & skip futile retry
    calls.clear()
    out_log.write_text('INFO:     192.178.21.7:0 - "POST /mcp HTTP/1.1" 200 OK\n', encoding="utf-8")
    server.state._mcp_tracker = None

    async def fake_exec_401(_ext, _prompt, _imgs, **kw):
        calls.append(bool(kw.get("apply_prefix")))
        txt = "Local Shell Mcp 返回了 401 Unauthorized（鉴权已失效，请重新授权）。"
        yield {"kind": "delta", "text": txt}
        yield {"kind": "done", "final_text": txt, "tool_cards": 0, "in_tokens": 5, "out_tokens": 10}

    monkeypatch.setattr(server, "execute_web_turn", fake_exec_401)
    mid_chunks = asyncio.run(collect(body))
    assert len(calls) == 1, "mid-turn 401 must NOT trigger blind auto-retry"
    assert any(
        isinstance(c.get("bridgeEvent"), dict) and c["bridgeEvent"].get("stage") == "mcp_auth_expired"
        for c in mid_chunks
    )


def test_mcp_smart_rewakes_on_new_conversation_and_detects_unmounted_reply(tmp_path, monkeypatch):
    assert mcp_health.is_mcp_disconnect_reply(
        "1. @Local Shell Mcp 连接状态\n目前还是没有连上。本轮给到的工具列表里依然没有挂载任何 Local Shell Mcp 工具。", 0
    ) is True

    monkeypatch.setenv("LSM_STANDALONE_ROOT", str(tmp_path))
    cur_pid = os.getpid()
    _write_session(tmp_path, pid=cur_pid)
    monkeypatch.setattr(mcp_health, "_probe_healthz", lambda _url, _tr, force=False: True)

    sess_box = SimpleNamespace(conv_id="conv_old_111")
    dummy = SimpleNamespace(
        config={"permission_mode": "ask", "mcp_prefix": {"mode": "smart", "smart_idle_ttl_s": 3600}},
        resolve_prefix_settings=lambda: dummy.config["mcp_prefix"],
        session=sess_box,
    )

    mcp_health.mark_mcp_warm(dummy, pid=cur_pid, conv_id="conv_old_111")
    assert mcp_health.get_mcp_link_status(dummy)["state"] == "warm"

    # Switching to blank /app new chat (conv_id == "") or another conversation must require a fresh wake chip.
    sess_box.conv_id = ""
    st_blank = mcp_health.get_mcp_link_status(dummy)
    assert st_blank["state"] == "cold" and st_blank["reason"] == "new_conversation"
    assert mcp_health.should_auto_attach_mcp(dummy) == (True, "new_conversation")

    sess_box.conv_id = "conv_new_222"
    st_new = mcp_health.get_mcp_link_status(dummy)
    assert st_new["state"] == "cold" and st_new["reason"] == "new_conversation"


def test_auto_handoff_remounts_mcp_and_detects_reverse_unmounted_reply(tmp_path, monkeypatch):
    assert mcp_health.is_mcp_disconnect_reply(
        "当前这个交接后的新会话未挂载本机文件系统/终端工具（如 Local Shell MCP 或 Gemini Bridge），因此我无法直接读取。", 0
    ) is True

    monkeypatch.setenv("LSM_STANDALONE_ROOT", str(tmp_path))
    cur_pid = os.getpid()
    _write_session(tmp_path, pid=cur_pid)
    monkeypatch.setattr(mcp_health, "_probe_healthz", lambda _url, _tr, force=False: True)
    monkeypatch.setattr(server, "HANDOFFS_DIR", tmp_path / "handoffs")
    monkeypatch.setattr(server, "PENDING_HANDOFF_PATH", tmp_path / "pending_handoff.json")

    for mode in ("smart", "manual"):
        ext = server.ExtensionConnection(
            ws=SimpleNamespace(send_text=AsyncMock()),
            client_id=f"ext_ho_{mode}",
            profile_id="default",
            url="https://gemini.google.com/app/conv_old_ho",
            active_model="Neon",
            editor_ready=True,
        )
        monkeypatch.setattr(server.state, "extensions", {ext.client_id: ext})
        monkeypatch.setattr(
            server.state,
            "config",
            {
                "profiles": {"active": "default", "items": {"default": {}}},
                "permission_mode": "ask",
                "gemini_mode": "chat",
                "thinking_level": "high",
                "mcp_prefix": {"mode": mode, "auto_retry_on_disconnect": True},
                "context_guard": {
                    "auto_handoff": True,
                    "auto_handoff_threshold_pct": 60,
                    "retain_recent_pct": 15,
                    "hard_warn_tokens": 250000,
                },
            },
        )
        monkeypatch.setattr(server.state, "turn_lock", asyncio.Lock())
        monkeypatch.setattr(server.state, "broadcast_companion", AsyncMock())
        monkeypatch.setattr(server.state, "record_last_session", lambda *a, **kw: None)
        server.state._mcp_tracker = None
        server.state.session.reset()
        server.state.session.conv_id = "conv_old_ho"
        server.state.session.turn_count = 12
        server.state.session.est_input_tokens = 160000
        server.state.session.tool_card_count = 3
        mcp_health.mark_mcp_warm(server.state, pid=cur_pid, conv_id="conv_old_ho")

        switched_think: list[str] = []

        async def fake_send_req(_ext, payload, timeout_s=15.0):
            if payload.get("type") == "EXTRACT_CONVERSATION":
                return {
                    "ok": True,
                    "url": "https://gemini.google.com/app/conv_old_ho",
                    "conversationId": "conv_old_ho",
                    "title": "Old Chat",
                    "messages": [
                        {"role": "user", "text": "older history one " * 3000},
                        {"role": "assistant", "text": "older reply one " * 3000},
                        {"role": "user", "text": "older history two " * 3000},
                        {"role": "assistant", "text": "older reply two " * 3000},
                        {"role": "user", "text": "recent hi"},
                        {"role": "assistant", "text": "recent hello"},
                    ],
                }
            if payload.get("type") == "NEW_CHAT":
                return {"type": "NEW_CHAT_DONE", "ok": True, "url": "https://gemini.google.com/app", "activeModel": "Neon", "thinkingLevel": "low"}
            if payload.get("type") == "SWITCH_THINKING":
                switched_think.append(str(payload.get("target") or ""))
                return {"type": "THINKING_RESULT", "ok": True, "switched": True, "activeModel": "Neon", "thinkingLevel": str(payload.get("target") or "")}
            return {"ok": True}

        monkeypatch.setattr(server.state, "send_ext_request", fake_send_req)

        seen_calls: list[tuple[bool, str]] = []

        async def fake_exec(_ext, prompt, _imgs, **kw):
            seen_calls.append((bool(kw.get("apply_prefix")), prompt))
            txt = "已压缩摘要" if not kw.get("count_in_session", True) else "交接后继续执行完成"
            yield {"kind": "delta", "text": txt}
            yield {"kind": "done", "final_text": txt, "tool_cards": 1 if kw.get("apply_prefix") else 0, "in_tokens": 100, "out_tokens": 20}

        monkeypatch.setattr(server, "execute_web_turn", fake_exec)
        body = {"contents": [{"role": "user", "parts": [{"text": "继续"}]}]}

        async def collect():
            return [ch async for ch in server.stream_turn_chunks(body, "gemini-web")]

        chunks = asyncio.run(collect())
        assert len(seen_calls) == 2, f"expected summary turn + post-handoff turn in mode={mode}"
        assert seen_calls[1][0] is True, f"post-handoff turn MUST auto-mount MCP in mode={mode}"
        assert switched_think == ["high"], f"post-handoff NEW_CHAT must restore thinking_level=high in mode={mode}"
        assert ext.thinking_level == "high"
        assert "[Session Handoff Brief]" in seen_calls[1][1]
        assert any(
            isinstance(c.get("bridgeEvent"), dict) and c["bridgeEvent"].get("stage") == "mcp_auto_wake"
            for c in chunks
        )


def test_mcp_preflight_workspace_mismatch_and_resumed_cd_memory_isolation(tmp_path, monkeypatch):
    from rich.console import Console
    from bridge.features.router import FeatureRouter
    from bridge.features import lsm_workspace as lsm_ws
    from bridge.tui.turn_ui import is_canned_refusal

    assert is_canned_refusal("由于程序代码的局限，我没法办到。") is True

    # 1) Preflight blocks /mcp on workspace mismatch & protected workspace, allows when aligned
    monkeypatch.setenv("LSM_STANDALONE_ROOT", str(tmp_path))
    _write_session(tmp_path, pid=os.getpid(), workspace_root=r"E:\MoviePick-java")
    monkeypatch.setattr(mcp_health, "_probe_healthz", lambda _url, _tr, force=False: True)
    dummy = SimpleNamespace(
        config={"permission_mode": "ask", "mcp_prefix": {"mode": "smart"}},
        resolve_prefix_settings=lambda: dummy.config["mcp_prefix"],
        session=SimpleNamespace(conv_id=""),
    )
    pf_prot = mcp_health.evaluate_mcp_preflight(
        dummy, cli_cwd=r"D:\Documents\deepseek-harness\default-workspace", explicit_mcp=True, directive_cmd="mcp"
    )
    assert pf_prot["action"] == "block" and pf_prot["code"] == "mcp_protected_workspace"

    monkeypatch.setattr(lsm_ws, "is_safe_lsm_workspace", lambda _p: True)
    pf_mis = mcp_health.evaluate_mcp_preflight(
        dummy, cli_cwd=r"D:\Documents\mygame\bff-pet", explicit_mcp=True, directive_cmd="mcp"
    )
    assert pf_mis["action"] == "block" and pf_mis["code"] == "mcp_workspace_mismatch"

    pf_ok = mcp_health.evaluate_mcp_preflight(
        dummy, cli_cwd=r"E:\MoviePick-java", explicit_mcp=True, directive_cmd="mcp"
    )
    assert pf_ok["action"] == "allow"

    # 2) TUI status bar shows ●MCP目录错位 when CLI cwd != LSM workspace_root
    sess_mis = SimpleNamespace(
        cli_mod=cli_mod,
        feature_router=SimpleNamespace(cwd=Path(r"D:\Documents\mygame\bff-pet")),
        state_lock=threading.Lock(),
        state_cache={
            "data": {
                "ok": True, "extension_connected": True,
                "extension": {"active_model": "Neon", "chat_mode": "Chat", "thinking_level": "high"},
                "config": {"permission_mode": "ask"}, "session": {"turn_count": 2, "context_pct": 10}, "usage": {},
            }
        },
        mcp_status={"state": "warm", "workspace_root": r"E:\MoviePick-java"},
        toast_state={"text": "", "until": 0.0},
        transcript=SimpleNamespace(follow_bottom=True),
        is_busy=lambda: False,
    )
    assert "●MCP目录错位" in "".join(t[1] for t in build_status_bar(sess_mis))

    # 3) /resume + /cd must NOT inject new project's AGENTS.md into resumed historical conversation
    ws_a = tmp_path / "proj_a"
    ws_b = tmp_path / "proj_b"
    ws_a.mkdir()
    ws_b.mkdir()
    (ws_b / "AGENTS.md").write_text("# Project B Rules\n", encoding="utf-8")
    router = FeatureRouter(project_root=tmp_path, cwd=ws_a)
    con = Console(record=True)
    router.preprocess_prompt("/resume 3", con)
    assert router._session_resumed is True
    router.handle_command(f"/cd {ws_b}", con, None, "http://127.0.0.1:18765", lambda _p: (0, ""), lambda: {})
    out_prompt = router.preprocess_prompt("继续吧", con)
    assert "Project B Rules" not in out_prompt, "resumed chat must never inject another project's AGENTS.md after /cd"
    # After /clear, fresh session loads Project B's AGENTS.md normally
    router.preprocess_prompt("/clear", con)
    fresh_prompt = router.preprocess_prompt("开始新任务", con)
    assert "Project B Rules" in fresh_prompt

    # 4) session_store persists per-conversation workspace_root
    monkeypatch.setattr(server, "LAST_SESSION_PATH", tmp_path / "last_session.json")
    server.state.record_last_session("default", "https://gemini.google.com/app/conv_ws_1", "MoviePick", turns=4, workspace_root=r"E:\MoviePick-java")
    assert server.state.get_conversation_workspace("default", "conv_ws_1") == r"E:\MoviePick-java"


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
    assert done1["context_tool_units"] == 33
    assert server.state.session.tool_card_count == 33
    assert server.state.session.total_est_tokens(2000) > 66000

    # Case 2: Pure cloud Task turn (0 LSM calls, 0 DOM cards, 20 trajectory steps)
    done2 = asyncio.run(_run_turn(lsm_delta=0, steps=20, dom_cards=0))
    assert done2["tool_cards"] == 0, "must NOT falsely mark MCP calls when lsm_delta=0 and dom_cards=0"
    assert done2["context_tool_units"] == 10
    assert server.state.session.tool_card_count == 43
