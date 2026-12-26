"""Extension & Companion WebSocket endpoints and static/media serving."""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse

from .config_helpers import _extract_conv_id, persist_config as save_config
from .state import ExtensionConnection
from .ws_sync import initial_post_connect_sync

logger = logging.getLogger("gemini_bridge")

_ACK_MSG_TYPES = frozenset({
    "MODELS_LIST", "THINKING_RESULT", "CHAT_MODE_RESULT", "PERMISSION_MODE_RESULT", "APPROVAL_RESULT",
    "CONVERSATIONS_LIST", "CONVERSATION_OPENED", "CONVERSATION_EXTRACTED", "CONVERSATION_RENAMED",
    "CONVERSATION_DELETED", "STOP_TURN_RESULT", "DOM_INSPECT_RESULT", "NEW_CHAT_DONE",
    "UPLOAD_RESULT", "RELOAD_ACK", "COMMAND_ERROR",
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
    prev_cid = _extract_conv_id(conn.url)
    if msg.get("url") is not None:
        conn.url = str(msg.get("url") or "")
    new_cid = _extract_conv_id(conn.url)
    if prev_cid and new_cid and prev_cid != new_cid:
        state.session.reset()
    if msg.get("activeModel") is not None:
        conn.active_model = str(msg.get("activeModel") or "")
    if "thinkingLevel" in msg:
        conn.thinking_level = str(msg.get("thinkingLevel") or "")
    elif conn.active_model.strip().lower() in {"auto", "自动", "gemini auto"}:
        conn.thinking_level = ""
    if msg.get("chatMode"):
        inc = str(msg.get("chatMode"))
        if not (conn.chat_mode == "Task" and inc == "Chat" and conn.url and not conn.url.rstrip("/").endswith("/app")):
            conn.chat_mode = inc
    if isinstance(msg.get("availableModels"), list) and msg["availableModels"]:
        conn.available_models = [str(x) for x in msg["availableModels"]]
    if isinstance(msg.get("availableThinkingLevels"), list) and msg["availableThinkingLevels"]:
        conn.available_thinking_levels = [str(x) for x in msg["availableThinkingLevels"]]
    if isinstance(msg.get("aaStats"), dict):
        conn.aa_stats = msg["aaStats"]
    if conn.url and hasattr(state, "restore_session_metrics_for_conv"):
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
        elif conn.active_model.strip().lower() in {"auto", "自动", "gemini auto"}:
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
