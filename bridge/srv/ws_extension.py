"""Extension & Companion WebSocket endpoints and static/media serving."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse

from bridge.constants import is_auto_model_name
from bridge.features.updater import APP_VERSION as BRIDGE_VERSION, MIN_EXTENSION_VERSION

from .config_helpers import _extract_conv_id, persist_config as save_config
from .state import ExtensionConnection
from .ws_sync import initial_post_connect_sync

logger = logging.getLogger("gemini_bridge")


def build_health_payload(state: Any) -> Dict[str, Any]:
    ext = state.get_active_extension()
    return {
        "ok": True,
        "pid": os.getpid(),
        "version": BRIDGE_VERSION,
        "min_extension_version": MIN_EXTENSION_VERSION,
        "extension_connected": ext is not None,
        "editor_ready": bool(getattr(ext, "editor_ready", False)) if ext is not None else False,
        "page_healthy": bool(getattr(ext, "page_healthy", True)) if ext is not None else False,
        "page_issue": str(getattr(ext, "page_issue", "") or "") if ext is not None else "offline",
        "page_issue_detail": str(getattr(ext, "page_issue_detail", "") or "") if ext is not None else "",
        "active_profile": state.active_profile_id(),
        "uptime_s": int(time.time() - state.started_at),
        "busy": bool(state.turn_lock.locked() or getattr(state, "stop_in_progress", False)),
        "lock_owner": state.turn_lock_owner,
    }


async def recheck_extension_page_health(state: Any, ext: ExtensionConnection, timeout_s: float = 3.5) -> bool:
    """Re-verify an unhealthy extension tab via live INSPECT_DOM before rejecting a turn or callback."""
    if getattr(ext, "page_healthy", True):
        return True
    try:
        resp = await state.send_ext_request(ext, {"type": "INSPECT_DOM", "action": "summary"}, timeout_s=timeout_s)
        data = (resp or {}).get("data") if isinstance(resp, dict) else None
        if isinstance(data, dict):
            if "pageHealthy" in data:
                ext.page_healthy = bool(data.get("pageHealthy"))
                ext.page_issue = str(data.get("pageIssue") or "")
                ext.page_issue_detail = str(data.get("pageIssueDetail") or "")
            if "editorFound" in data:
                ext.editor_ready = bool(data.get("editorFound"))
            if data.get("url"):
                ext.url = str(data["url"])
            await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
    except Exception as exc:
        logger.debug("Live page health recheck skipped: %s", exc)
    return bool(getattr(ext, "page_healthy", True))

_ACK_MSG_TYPES = frozenset({
    "MODELS_LIST", "THINKING_RESULT", "CHAT_MODE_RESULT", "PERMISSION_MODE_RESULT", "APPROVAL_RESULT",
    "CONVERSATIONS_LIST", "CONVERSATION_OPENED", "CONVERSATION_EXTRACTED", "CONVERSATION_RENAMED",
    "CONVERSATION_DELETED", "STOP_TURN_RESULT", "DOM_INSPECT_RESULT", "MCP_PROBE_RESULT", "NEW_CHAT_DONE",
    "UPLOAD_RESULT", "DOWNLOAD_FILE_RESULT", "RELOAD_ACK", "COMMAND_ERROR",
})


def register_ws_routes(app: FastAPI, state: Any, static_dir: Path, trusted_origin_fn: Any) -> None:
    @app.websocket("/ws/extension")
    async def extension_websocket(ws: WebSocket) -> None:
        token = ws.query_params.get("token") or ""
        if not token or not secrets.compare_digest(token, state.token):
            await ws.close(code=4001, reason="Unauthorized")
            return
        await ws.accept()
        conn = ExtensionConnection(
            ws=ws, client_id="ext_" + uuid.uuid4().hex[:8],
            profile_id=ws.query_params.get("profileId") or state.active_profile_id(),
        )
        state.extensions[conn.client_id] = conn
        await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
        asyncio.create_task(initial_post_connect_sync(state, conn))

        try:
            while True:
                raw = await ws.receive_text()
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue
                conn.last_seen = time.time()
                mtype = msg.get("type")
                if mtype == "PING":
                    await ws.send_text(json.dumps({"type": "PONG", "ts": time.time()}))
                    continue

                if mtype == "HELLO":
                    _apply_hello_update(state, conn, msg)
                    req_id = msg.get("requestId")
                    if req_id and req_id in state.pending_requests and not state.pending_requests[req_id].done():
                        state.pending_requests[req_id].set_result(msg)
                    await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
                    continue

                if mtype == "OFFICIAL_USAGE":
                    state.official_usage[conn.profile_id or state.active_profile_id()] = msg
                    req_id = msg.get("requestId")
                    if req_id and req_id in state.pending_requests and not state.pending_requests[req_id].done():
                        state.pending_requests[req_id].set_result(msg)
                    await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
                    continue

                if mtype == "QUOTA_NOTICE":
                    state.quota_notices[conn.profile_id or state.active_profile_id()] = {
                        "message": msg.get("message", ""), "resetAt": msg.get("resetAt", ""),
                        "ts": datetime.now().isoformat(timespec="seconds"),
                    }
                    await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
                    continue

                if mtype == "CHAT_MODE_CHANGED":
                    if msg.get("chatMode"):
                        conn.chat_mode = str(msg["chatMode"])
                        await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
                    turn_id = msg.get("turnId")
                    if turn_id and turn_id in state.active_turn_queues:
                        await state.active_turn_queues[turn_id].put(msg)
                    continue

                if mtype == "HEALTH_CHANGED":
                    if "pageHealthy" in msg:
                        conn.page_healthy = bool(msg.get("pageHealthy"))
                        conn.page_issue = str(msg.get("pageIssue") or "")
                        conn.page_issue_detail = str(msg.get("pageIssueDetail") or "")
                    if "editorReady" in msg:
                        conn.editor_ready = bool(msg.get("editorReady"))
                    if msg.get("url"):
                        conn.url = str(msg["url"])
                    await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
                    continue

                if mtype in _ACK_MSG_TYPES:
                    _apply_ack_update(state, conn, mtype, msg)
                    req_id = msg.get("requestId")
                    if req_id and req_id in state.pending_requests and not state.pending_requests[req_id].done():
                        state.pending_requests[req_id].set_result(msg)
                    await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
                    continue

                turn_id = msg.get("turnId")
                if turn_id and turn_id in state.active_turn_queues:
                    await state.active_turn_queues[turn_id].put(msg)
        except WebSocketDisconnect:
            logger.info("Extension disconnected: client_id=%s", conn.client_id)
        except Exception as exc:
            logger.warning("Extension WS error (%s): %s", conn.client_id, exc)
        finally:
            state.extensions.pop(conn.client_id, None)
            await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})

    @app.get("/")
    async def companion_index() -> FileResponse:
        index_file = static_dir / "index.html"
        if not index_file.exists():
            raise HTTPException(status_code=404, detail="Companion UI not built yet.")
        return FileResponse(str(index_file))

    @app.get("/media/{filename}")
    async def serve_media(filename: str) -> FileResponse:
        target = state.media_store.resolve_safe_path(filename)
        if not target:
            raise HTTPException(status_code=404, detail="Media file not found.")
        return FileResponse(str(target))

    @app.websocket("/ws/companion")
    async def companion_websocket(ws: WebSocket) -> None:
        origin = ws.headers.get("origin")
        if origin and not trusted_origin_fn(origin):
            await ws.close(code=1008)
            return
        await ws.accept()
        state.companions.append(ws)
        try:
            await ws.send_text(json.dumps({"type": "STATE", "state": state.snapshot()}, ensure_ascii=False))
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            if ws in state.companions:
                state.companions.remove(ws)


def _apply_hello_update(state: Any, conn: ExtensionConnection, msg: dict) -> None:
    if msg.get("clientId"):
        conn.version = str(msg.get("version") or conn.version)
    if msg.get("profileId"):
        conn.profile_id = str(msg["profileId"])
    if msg.get("tabId") is not None:
        conn.tab_id = msg.get("tabId")
    turn_busy = bool(getattr(state, "turn_lock", None) and state.turn_lock.locked())
    prev_cid = _extract_conv_id(conn.url)
    if msg.get("url") is not None:
        conn.url = str(msg.get("url") or "")
    new_cid = _extract_conv_id(conn.url)
    cur_sess_cid = str(getattr(state.session, "conv_id", "") or "").strip()
    if not turn_busy:
        if new_cid:
            if (prev_cid and prev_cid != new_cid) or (cur_sess_cid and cur_sess_cid != new_cid):
                state.session.reset()
        elif prev_cid or cur_sess_cid or (isinstance(msg.get("userTurns"), int) and msg["userTurns"] == 0):
            state.session.reset()
    if msg.get("activeModel") is not None:
        conn.active_model = str(msg.get("activeModel") or "")
    if "thinkingLevel" in msg:
        conn.thinking_level = str(msg.get("thinkingLevel") or "")
    elif is_auto_model_name(conn.active_model):
        conn.thinking_level = ""
    if msg.get("chatMode"):
        inc = str(msg.get("chatMode"))
        on_conv_page = bool(new_cid)
        if not (conn.chat_mode == "Task" and inc == "Chat" and (turn_busy or on_conv_page)):
            conn.chat_mode = inc
    if isinstance(msg.get("availableModels"), list) and msg["availableModels"]:
        conn.available_models = [str(x) for x in msg["availableModels"]]
    if isinstance(msg.get("availableThinkingLevels"), list) and msg["availableThinkingLevels"]:
        conn.available_thinking_levels = [str(x) for x in msg["availableThinkingLevels"]]
    if isinstance(msg.get("aaStats"), dict):
        conn.aa_stats = msg["aaStats"]
    if not turn_busy:
        if conn.url and hasattr(state, "bind_session_conversation"):
            state.bind_session_conversation(conn.url, profile_id=conn.profile_id, restore=True)
        elif conn.url and hasattr(state, "restore_session_metrics_for_conv"):
            state.restore_session_metrics_for_conv(conn.profile_id, conn.url)
        ctx_stats = msg.get("contextStats")
        if isinstance(ctx_stats, dict) and int(ctx_stats.get("turns") or 0) > 0:
            state.session.turn_count = max(state.session.turn_count, int(ctx_stats.get("turns") or 0))
            state.session.est_input_tokens = max(state.session.est_input_tokens, int(ctx_stats.get("estInTokens") or 0))
            state.session.est_output_tokens = max(state.session.est_output_tokens, int(ctx_stats.get("estOutTokens") or 0))
            state.session.tool_card_count = max(state.session.tool_card_count, int(ctx_stats.get("toolCards") or 0))
        elif isinstance(msg.get("userTurns"), int) and msg["userTurns"] > state.session.turn_count:
            state.session.turn_count = msg["userTurns"]
            if state.session.est_input_tokens == 0:
                state.session.est_input_tokens = msg["userTurns"] * 1200
    conn.editor_ready = bool(msg.get("editorReady", conn.editor_ready))
    if "pageHealthy" in msg:
        conn.page_healthy = bool(msg.get("pageHealthy"))
        conn.page_issue = str(msg.get("pageIssue") or "")
        conn.page_issue_detail = str(msg.get("pageIssueDetail") or "")
    if isinstance(msg.get("capabilities"), dict):
        conn.capabilities = dict(msg["capabilities"])


def _apply_ack_update(state: Any, conn: ExtensionConnection, mtype: str, msg: dict) -> None:
    if mtype == "MODELS_LIST":
        if msg.get("url"):
            conn.url = str(msg["url"])
        if msg.get("activeModel"):
            conn.active_model = str(msg["activeModel"])
        if "thinkingLevel" in msg:
            conn.thinking_level = str(msg.get("thinkingLevel") or "")
        elif is_auto_model_name(conn.active_model):
            conn.thinking_level = ""
        if isinstance(msg.get("models"), list) and msg["models"]:
            conn.available_models = [str(x) for x in msg["models"]]
        if msg.get("switched") and conn.active_model:
            state.config["preferred_model"] = conn.active_model
            try:
                save_config(state.config)
            except Exception:
                pass
    elif mtype == "THINKING_RESULT":
        if "thinkingLevel" in msg:
            conn.thinking_level = str(msg.get("thinkingLevel") or "")
        if msg.get("activeModel"):
            conn.active_model = str(msg["activeModel"])
        if isinstance(msg.get("levels"), list) and msg["levels"]:
            conn.available_thinking_levels = [str(x) for x in msg["levels"]]
    elif mtype == "NEW_CHAT_DONE" and msg.get("ok"):
        if msg.get("url"):
            conn.url = str(msg["url"])
        if msg.get("activeModel"):
            conn.active_model = str(msg["activeModel"])
        if "thinkingLevel" in msg:
            conn.thinking_level = str(msg.get("thinkingLevel") or "")
        if msg.get("chatMode"):
            conn.chat_mode = str(msg["chatMode"])
    elif mtype == "CHAT_MODE_RESULT" and msg.get("chatMode"):
        conn.chat_mode = str(msg["chatMode"])
    elif mtype == "DOM_INSPECT_RESULT" and isinstance(msg.get("data"), dict):
        d = msg["data"]
        if "pageHealthy" in d:
            conn.page_healthy = bool(d.get("pageHealthy"))
            conn.page_issue = str(d.get("pageIssue") or "")
            conn.page_issue_detail = str(d.get("pageIssueDetail") or "")
        if "editorFound" in d:
            conn.editor_ready = bool(d.get("editorFound"))
        if d.get("url"):
            conn.url = str(d["url"])
