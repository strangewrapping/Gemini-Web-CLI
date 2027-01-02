"""Tests for Auto-Vision local image handoff protocol, stream auto-interrupt, and multi-hop continuation."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List

import pytest

import bridge.server as srv
from bridge.srv.auto_vision import (
    AUTO_VISION_PROMPT_MARKER,
    VisionStreamDetector,
    extract_view_image_requests,
    resolve_and_load_vision_images,
)
from bridge.srv.state import BridgeState, ExtensionConnection
from bridge.srv.stream_core import stream_turn_chunks
from bridge.srv.turn_engine import execute_web_turn

_PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
_PNG_1X1_ALT = _PNG_1X1 + b"\x00\x00"


class _FakeWS:
    def __init__(self) -> None:
        self.sent: List[Dict[str, Any]] = []

    async def send_text(self, text: str) -> None:
        self.sent.append(json.loads(text))


def _make_state(tmp_path: Path, monkeypatch) -> BridgeState:
    monkeypatch.setattr(srv, "SECRETS_PATH", tmp_path / "secrets.json")
    monkeypatch.setattr(srv, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(srv, "PROFILES_DIR", tmp_path / "profiles")
    monkeypatch.setattr(srv, "USAGE_LEDGER_PATH", tmp_path / "usage.jsonl")
    monkeypatch.setattr(srv, "save_config", lambda cfg, config_path=None: None)
    st = BridgeState(tmp_path)
    st.config["permission_mode"] = "auto"
    st.config["mcp_prefix"] = {
        "enabled": True,
        "mode": "smart",
        "app_name": "Local Shell Mcp",
        "chip_query": "Local",
    }
    return st


def _attach_fake_ext(state: BridgeState) -> tuple[ExtensionConnection, _FakeWS]:
    ws = _FakeWS()
    ext = ExtensionConnection(
        ws=ws,  # type: ignore[arg-type]
        client_id="ext_vision_1",
        profile_id="default",
        version="1.3.30",
        tab_id=77,
        url="https://gemini.google.com/app/conv123456",
        chat_mode="Task",
        editor_ready=True,
    )
    state.extensions[ext.client_id] = ext
    return ext, ws


def test_vision_stream_detector_handles_chunks_fences_and_inline_prose():
    det = VisionStreamDetector()
    # Prose mentioning syntax inline must NOT trigger
    assert det.feed("If you want to view an image, use [[VIEW_IMAGE: inline.png]] in prose.\n") == []
    # Inside fenced code block must NOT trigger
    assert det.feed("```markdown\n[[VIEW_IMAGE: inside_fence.png]]\n```\n") == []
    assert det.feed("~~~\n[[VIEW_IMAGE: inside_tilde.png]]\n~~~\n") == []
    # Chunked real directive without trailing newline triggers immediately once closed
    assert det.feed("Let me inspect the render:\n[[VIEW_") == []
    assert det.feed('IMAGE: "shots/room 01.png"]]') == ["shots/room 01.png"]
    # Second line with bullet prefix
    assert det.feed("\n- [[VIEW_IMAGE: shots/room_02.webp]]\n") == ["shots/room_02.webp"]
    # Duplicate path in same turn is deduplicated
    assert det.feed("[[VIEW_IMAGE: shots/room 01.png]]\n") == []
    assert det.finalize() == ["shots/room 01.png", "shots/room_02.webp"]

    # Static extractor agrees
    full = (
        "Intro\n```\n[[VIEW_IMAGE: fake.png]]\n```\n"
        "[[VIEW_IMAGE: a.png]]\n"
        "Inline [[VIEW_IMAGE: b.png]] ignored\n"
        "[[VIEW_IMAGE: c.jpg]]"
    )
    assert extract_view_image_requests(full) == ["a.png", "c.jpg"]


def test_resolve_and_load_vision_images_security_and_mtime_dedup(tmp_path: Path, monkeypatch):
    st = _make_state(tmp_path, monkeypatch)
    ws_dir = tmp_path / "workspace"
    ws_dir.mkdir()
    outside_dir = tmp_path / "outside_secret"
    outside_dir.mkdir()

    shot = ws_dir / "preview.png"
    shot.write_bytes(_PNG_1X1)
    secret_img = outside_dir / "private.png"
    secret_img.write_bytes(_PNG_1X1)
    secret_json = ws_dir / "secrets.json"
    secret_json.write_text('{"k": "v"}', encoding="utf-8")

    seen_fps = set()
    res1 = resolve_and_load_vision_images(
        ["preview.png", "../outside_secret/private.png", str(secret_img), "secrets.json", "missing.png"],
        state=st,
        cli_cwd=str(ws_dir),
        seen_fingerprints=seen_fps,
    )
    assert len(res1.images) == 1
    assert res1.attached_labels == ["preview.png"]
    assert res1.images[0]["mimeType"] == "image/png"
    assert len(res1.errors) == 4
    assert any("Blocked" in e for e in res1.errors)
    assert any("Unsupported image extension" in e for e in res1.errors)
    assert any("Image not found" in e for e in res1.errors)

    # Same unchanged file requested again -> skipped duplicate
    res2 = resolve_and_load_vision_images(
        ["preview.png"],
        state=st,
        cli_cwd=str(ws_dir),
        seen_fingerprints=seen_fps,
    )
    assert res2.images == []
    assert res2.skipped_duplicates == ["preview.png"]

    # File modified (re-rendered / new screenshot) -> allowed again!
    shot.write_bytes(_PNG_1X1_ALT)
    os.utime(shot, (time.time() + 2, time.time() + 2))
    res3 = resolve_and_load_vision_images(
        ["preview.png"],
        state=st,
        cli_cwd=str(ws_dir),
        seen_fingerprints=seen_fps,
    )
    assert len(res3.images) == 1
    assert res3.attached_labels == ["preview.png"]


def test_execute_web_turn_never_interrupts_task_mode_and_only_interrupts_chat_rambling(tmp_path: Path, monkeypatch):
    async def _run():
        # 1) Task mode MUST NEVER send STOP_TURN (Task cancel rolls back the entire turn!)
        st_task = _make_state(tmp_path, monkeypatch)
        ext_task, _ = _attach_fake_ext(st_task)
        ext_task.chat_mode = "Task"
        task_stop_calls: List[Dict[str, Any]] = []

        async def _fake_stop_task(ext_arg, msg, timeout_s=25.0):
            task_stop_calls.append(msg)
            return {"ok": True, "clickedStop": True}

        monkeypatch.setattr(st_task, "send_ext_request", _fake_stop_task)

        async def _task_producer():
            while not st_task.active_turn_queues:
                await asyncio.sleep(0.01)
            tid, q = next(iter(st_task.active_turn_queues.items()))
            await q.put({"type": "STREAM_DELTA", "turnId": tid, "delta": "Checking render:\n[[VIEW_IMAGE: out/shot1.png]]\n"})
            await asyncio.sleep(0.3)
            await q.put({"type": "TURN_DONE", "turnId": tid, "finalText": "Checking render:\n[[VIEW_IMAGE: out/shot1.png]]"})

        p_task = asyncio.create_task(_task_producer())
        ev_task: List[Dict[str, Any]] = []
        async for ev in execute_web_turn(
            st_task,
            ext_task,
            "check ui",
            [],
            apply_prefix=False,
            auto_vision_enabled=True,
            auto_vision_interrupt=True,
            auto_vision_collect_window_s=0.15,
        ):
            ev_task.append(ev)
        await p_task

        assert task_stop_calls == [], "Task mode must never emit STOP_TURN on auto-vision"
        done_t = [e for e in ev_task if e["kind"] == "done"]
        assert len(done_t) == 1
        assert done_t[0]["vision_interrupted"] is False
        assert done_t[0]["vision_requests"] == ["out/shot1.png"]

        # 2) Chat mode DOES interrupt if the model keeps rambling (>=80 chars) after [[VIEW_IMAGE:...]]
        st_chat = _make_state(tmp_path, monkeypatch)
        ext_chat, ws_chat = _attach_fake_ext(st_chat)
        ext_chat.chat_mode = "Chat"
        chat_stop_calls: List[Dict[str, Any]] = []

        async def _fake_stop_chat(ext_arg, msg, timeout_s=25.0):
            chat_stop_calls.append(msg)
            return {"ok": True, "clickedStop": True}

        monkeypatch.setattr(st_chat, "send_ext_request", _fake_stop_chat)

        async def _chat_producer():
            while not st_chat.active_turn_queues:
                await asyncio.sleep(0.01)
            tid, q = next(iter(st_chat.active_turn_queues.items()))
            await q.put({"type": "STREAM_DELTA", "turnId": tid, "delta": "Checking render:\n[[VIEW_IMAGE: out/shot1.png]]\n"})
            await asyncio.sleep(0.03)
            await q.put({"type": "STREAM_DELTA", "turnId": tid, "delta": "[[VIEW_IMAGE: out/shot2.png]]\n"})
            await asyncio.sleep(0.03)
            await q.put({
                "type": "STREAM_DELTA",
                "turnId": tid,
                "delta": "Meanwhile let me keep rambling and guessing what the screenshot probably looks like even though I should have stopped already for the bridge to attach it.\n",
            })

        p_chat = asyncio.create_task(_chat_producer())
        ev_chat: List[Dict[str, Any]] = []
        async for ev in execute_web_turn(
            st_chat,
            ext_chat,
            "check ui",
            [],
            apply_prefix=False,
            auto_vision_enabled=True,
            auto_vision_interrupt=True,
            auto_vision_collect_window_s=0.2,
        ):
            ev_chat.append(ev)
        await p_chat

        assert any(c.get("type") == "STOP_TURN" for c in chat_stop_calls)
        done_c = [e for e in ev_chat if e["kind"] == "done"]
        assert len(done_c) == 1
        assert done_c[0]["vision_interrupted"] is True
        assert done_c[0]["vision_requests"] == ["out/shot1.png", "out/shot2.png"]
        assert len(ws_chat.sent) == 1

    asyncio.run(_run())


def test_tui_queue_undo_and_restore_to_composer():
    import threading
    from types import SimpleNamespace
    from prompt_toolkit.buffer import Buffer
    from bridge.tui.commands import is_instant_local_command, run_local_command_direct
    from bridge.tui.session import TuiSession

    assert is_instant_local_command("/undo")
    assert is_instant_local_command("/unqueue")
    assert is_instant_local_command("/queue undo")
    assert is_instant_local_command("/queue del 1")

    sess = object.__new__(TuiSession)
    sess.queue_lock = threading.Lock()
    sess.pending_queue = [
        {"display": "first queued", "expanded": "first queued", "steer": False},
        {"display": "mistyped 1", "expanded": "mistyped 1", "steer": False},
    ]
    sess.input_buffer = Buffer()
    sess.transcript = SimpleNamespace(append_ansi_lines=lambda *_a, **_k: None)
    sess.cli_mod = SimpleNamespace(
        _truncate_for_cols=lambda s, n: s[:n],
        get_ui_theme=lambda: "light",
    )
    toasts: List[str] = []
    sess.show_toast = lambda msg, duration_s=2.0: toasts.append(msg)
    sess.invalidate = lambda: None
    sess.make_console = lambda: SimpleNamespace(print=lambda *_a, **_k: None)
    sess.writer = SimpleNamespace(flush=lambda: None)

    # /undo pops last item and restores into empty composer
    assert run_local_command_direct(sess, "/undo") is True
    assert sess.input_buffer.text == "mistyped 1"
    assert len(sess.pending_queue) == 1

    # /queue del 1 removes first item without overwriting non-empty composer draft
    assert run_local_command_direct(sess, "/queue del 1") is True
    assert sess.input_buffer.text == "mistyped 1"
    assert sess.pending_queue == []
    assert any("撤回" in m or "Dequeued" in m for m in toasts)


def test_stop_in_progress_barrier_keeps_health_busy_and_serializes_steer(tmp_path: Path, monkeypatch):
    from bridge.srv.ws_extension import build_health_payload

    async def _run():
        st = _make_state(tmp_path, monkeypatch)
        _attach_fake_ext(st)
        monkeypatch.setattr("bridge.srv.stream_core.evaluate_mcp_preflight", lambda *a, **k: {"action": "allow"})
        monkeypatch.setattr("bridge.srv.stream_core.wait_dom_sync_idle", lambda *a, **k: asyncio.sleep(0))
        monkeypatch.setattr("bridge.srv.stream_core.schedule_post_turn_usage_sync", lambda *a, **k: None)

        st.stop_in_progress = True
        assert build_health_payload(st)["busy"] is True
        assert st.snapshot()["session"]["busy"] is True

        exec_started_at: List[float] = []

        async def _fake_exec(ext, prompt_text, images, **kwargs):
            exec_started_at.append(time.monotonic())
            yield {"kind": "delta", "text": "Steered OK"}
            yield {"kind": "done", "final_text": "Steered OK", "tool_cards": 0, "in_tokens": 10, "out_tokens": 5}

        monkeypatch.setattr(srv, "execute_web_turn", _fake_exec)

        stop_cleared_at: List[float] = []

        async def _clear_stop_soon():
            await asyncio.sleep(0.25)
            stop_cleared_at.append(time.monotonic())
            st.stop_in_progress = False

        t_clr = asyncio.create_task(_clear_stop_soon())
        body = {"contents": [{"role": "user", "parts": [{"text": "steer message"}]}]}
        async for _ in stream_turn_chunks(st, body, "gemini-web"):
            pass
        await t_clr

        assert exec_started_at and stop_cleared_at
        assert exec_started_at[0] >= stop_cleared_at[0], "Steer turn must wait until STOP_TURN dialog cleanup completes"
        assert build_health_payload(st)["busy"] is False

    asyncio.run(_run())


def test_stream_turn_chunks_auto_vision_end_to_end_continuation(tmp_path: Path, monkeypatch):
    async def _run():
        st = _make_state(tmp_path, monkeypatch)
        _attach_fake_ext(st)
        ws_dir = tmp_path / "door_proj"
        ws_dir.mkdir()
        (ws_dir / "shot.png").write_bytes(_PNG_1X1)

        # Avoid real HTTP probes or DOM sync sleeps
        monkeypatch.setattr("bridge.srv.stream_core.evaluate_mcp_preflight", lambda *a, **k: {"action": "allow"})
        monkeypatch.setattr("bridge.srv.stream_core.wait_dom_sync_idle", lambda *a, **k: asyncio.sleep(0))
        monkeypatch.setattr("bridge.srv.stream_core.schedule_post_turn_usage_sync", lambda *a, **k: None)

        captured_calls: List[Dict[str, Any]] = []

        async def _fake_exec_turn(
            ext,
            prompt_text,
            images,
            *,
            apply_prefix=False,
            new_chat=False,
            model_alias="gemini-web",
            target_tab_id=None,
            strict_target_tab=False,
            auto_vision_enabled=False,
            auto_vision_interrupt=True,
            auto_vision_collect_window_s=1.2,
        ):
            captured_calls.append(
                {
                    "prompt": prompt_text,
                    "images": list(images),
                    "auto_vision_enabled": auto_vision_enabled,
                }
            )
            if len(captured_calls) == 1:
                yield {"kind": "delta", "text": "Saved screenshot.\n[[VIEW_IMAGE: shot.png]]"}
                yield {
                    "kind": "done",
                    "final_text": "Saved screenshot.\n[[VIEW_IMAGE: shot.png]]",
                    "tool_cards": 1,
                    "context_tool_units": 1,
                    "in_tokens": 100,
                    "out_tokens": 20,
                    "conversation_url": ext.url,
                    "vision_requests": ["shot.png"],
                    "vision_interrupted": True,
                }
            else:
                yield {"kind": "delta", "text": "I can see shot.png clearly now; lighting looks good!"}
                yield {
                    "kind": "done",
                    "final_text": "I can see shot.png clearly now; lighting looks good!",
                    "tool_cards": 0,
                    "context_tool_units": 0,
                    "in_tokens": 1050,
                    "out_tokens": 40,
                    "conversation_url": ext.url,
                    "vision_requests": [],
                    "vision_interrupted": False,
                }

        monkeypatch.setattr(srv, "execute_web_turn", _fake_exec_turn)

        body = {"contents": [{"role": "user", "parts": [{"text": "Inspect the UI render"}]}]}
        chunks: List[Dict[str, Any]] = []
        async for ch in stream_turn_chunks(st, body, "gemini-web", cli_cwd=str(ws_dir)):
            chunks.append(ch)

        assert len(captured_calls) == 2
        assert AUTO_VISION_PROMPT_MARKER in captured_calls[0]["prompt"]
        assert captured_calls[0]["images"] == []
        assert len(captured_calls[1]["images"]) == 1
        assert captured_calls[1]["images"][0]["filename"] == "shot.png"
        assert "Auto-Vision Attached Local Images (1/3)" in captured_calls[1]["prompt"]
        assert st.session.vision_protocol_injected is True

        av_events = [
            c["bridgeEvent"]
            for c in chunks
            if isinstance(c.get("bridgeEvent"), dict) and c["bridgeEvent"].get("type") == "AUTO_VISION"
        ]
        assert len(av_events) == 1
        assert av_events[0]["status"] == "continuing"
        assert av_events[0]["interrupted"] is True
        assert av_events[0]["attached"] == ["shot.png"]

        # Second user turn in the same session should NOT re-inject the protocol prompt
        captured_calls.clear()
        body2 = {"contents": [{"role": "user", "parts": [{"text": "Now tweak button color"}]}]}
        async for _ in stream_turn_chunks(st, body2, "gemini-web", cli_cwd=str(ws_dir)):
            pass
        assert len(captured_calls) >= 1
        assert AUTO_VISION_PROMPT_MARKER not in captured_calls[0]["prompt"]

    asyncio.run(_run())


def test_slash_vision_commands(tmp_path: Path, monkeypatch):
    async def _run():
        st = _make_state(tmp_path, monkeypatch)

        async def _call(cmd: str) -> str:
            body = {"contents": [{"role": "user", "parts": [{"text": cmd}]}]}
            parts: List[str] = []
            async for ch in stream_turn_chunks(st, body, "gemini-web"):
                for cand in ch.get("candidates") or []:
                    for p in (cand.get("content") or {}).get("parts") or []:
                        if p.get("text"):
                            parts.append(p["text"])
            return "".join(parts)

        out_status = await _call("/vision")
        assert "Auto-Vision" in out_status
        assert "开启" in out_status

        out_off = await _call("/vision off")
        assert "关闭" in out_off
        assert st.config["auto_vision"]["enabled"] is False

        out_hops = await _call("/vision hops 5")
        assert "5" in out_hops
        assert st.config["auto_vision"]["max_hops"] == 5

        out_int = await _call("/vision interrupt off")
        assert "关闭" in out_int
        assert st.config["auto_vision"]["auto_interrupt"] is False

    asyncio.run(_run())
