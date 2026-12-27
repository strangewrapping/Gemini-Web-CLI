"""Session, conversation lifecycle (new/rename/delete/handoff), and directed callback REST routes."""

from __future__ import annotations

import json
import re
import sys
from typing import Any, Dict

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from bridge.features.callback import run_directed_callback

from .config_helpers import _RESERVED_APP_SEGMENTS, _extract_conv_id, _format_title_prefix, _sanitize_title_text
from .handoff import perform_handoff
from .mcp_health import get_mcp_link_status


def register_session_routes(app: FastAPI, state: Any, verify_api_auth: Any) -> None:
    @app.get("/api/mcp/status")
    async def api_mcp_status(force: bool = False) -> JSONResponse:
        return JSONResponse({"ok": True, "mcp": get_mcp_link_status(state, probe_http=True, force_probe=force)})
    @app.post("/api/session/new")
    async def api_new_chat(request: Request) -> JSONResponse:
        require_existing_tab = False
        try:
            raw_body = await request.body()
            if raw_body and raw_body.strip():
                pb = json.loads(raw_body.decode("utf-8"))
                if isinstance(pb, dict) and "require_existing_tab" in pb:
                    if not isinstance(pb["require_existing_tab"], bool):
                        raise HTTPException(status_code=400, detail="Field 'require_existing_tab' must be a boolean.")
                    require_existing_tab = pb["require_existing_tab"]
        except HTTPException:
            raise
        except Exception:
            pass
        ext = state.get_active_extension()
        if not ext:
            raise HTTPException(status_code=503, detail="Extension not connected.")
        async with state.turn_lock:
            payload: Dict[str, Any] = {"type": "NEW_CHAT"}
            if require_existing_tab:
                payload["requireExistingTab"] = True
            resp = await state.send_ext_request(ext, payload, timeout_s=20.0)
            if resp.get("type") == "COMMAND_ERROR" or resp.get("code") == "no_tab":
                return JSONResponse(
                    {"ok": False, "error_code": str(resp.get("code") or "no_tab"), "error": str(resp.get("error") or "No existing Gemini tab found.")},
                    status_code=503,
                )
            state.session.reset()
            state.clear_pending_handoff()
            ext.url = str(resp.get("url") or "https://gemini.google.com/app")
        snap = state.snapshot()
        await state.broadcast_companion({"type": "STATE", "state": snap})
        return JSONResponse({"ok": bool(resp.get("ok")), "state": snap})

    @app.post("/api/conversation/rename")
    async def api_rename_conversation(request: Request) -> JSONResponse:
        body = await request.json()
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="Request body must be a JSON object.")
        for fname in ("title", "prefix", "caller", "conversation_id"):
            if body.get(fname) is not None and not isinstance(body.get(fname), str):
                raise HTTPException(status_code=400, detail=f"Field '{fname}' must be a string.")
        title = _sanitize_title_text(body.get("title") or "", max_len=120)
        prefix = _format_title_prefix(body.get("prefix") or "", body.get("caller") or "")
        conv_id = str(body.get("conversation_id") or "").strip()
        if conv_id and (not re.fullmatch(r"[a-zA-Z0-9_-]{6,128}", conv_id) or conv_id in _RESERVED_APP_SEGMENTS):
            raise HTTPException(status_code=400, detail="Invalid 'conversation_id' format.")
        if not title and not prefix:
            raise HTTPException(status_code=400, detail="Provide 'title', 'prefix', or 'caller'.")
        ext = state.get_active_extension()
        if not ext:
            raise HTTPException(status_code=503, detail="Extension not connected.")
        if state.turn_lock.locked():
            raise HTTPException(status_code=409, detail="Busy generating another turn.")
        async with state.turn_lock:
            payload: Dict[str, Any] = {"type": "RENAME_CONVERSATION"}
            if title:
                payload["title"] = title
            if prefix:
                payload["prefix"] = prefix
            if conv_id:
                payload["conversationId"] = conv_id
            resp = await state.send_ext_request(ext, payload, timeout_s=15.0)
        ok = bool(resp.get("type") == "CONVERSATION_RENAMED" and resp.get("ok"))
        return JSONResponse({"ok": ok, "result": resp, "state": state.snapshot()}, status_code=200 if ok else 502)

    @app.post("/api/conversation/delete")
    async def api_delete_conversation(request: Request) -> JSONResponse:
        body: Dict[str, Any] = {}
        try:
            raw_body = await request.body()
            if raw_body and raw_body.strip():
                pb = json.loads(raw_body.decode("utf-8"))
                if not isinstance(pb, dict):
                    raise HTTPException(status_code=400, detail="Request body must be a JSON object.")
                body = pb
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid JSON body.")
        if body.get("conversation_id") is not None and not isinstance(body.get("conversation_id"), str):
            raise HTTPException(status_code=400, detail="Field 'conversation_id' must be a string.")
        ext = state.get_active_extension()
        if not ext:
            raise HTTPException(status_code=503, detail="Extension not connected.")
        if state.turn_lock.locked():
            raise HTTPException(status_code=409, detail="Busy generating another turn.")
        conv_id = str(body.get("conversation_id") or "").strip()
        if conv_id and (not re.fullmatch(r"[a-zA-Z0-9_-]{6,128}", conv_id) or conv_id in _RESERVED_APP_SEGMENTS):
            raise HTTPException(status_code=400, detail="Invalid 'conversation_id' format.")
        async with state.turn_lock:
            del_payload: Dict[str, Any] = {"type": "DELETE_CONVERSATION"}
            if conv_id:
                del_payload["conversationId"] = conv_id
            resp = await state.send_ext_request(ext, del_payload, timeout_s=15.0)
            ok = bool(resp.get("type") == "CONVERSATION_DELETED" and resp.get("ok"))
            deleted_id = str(resp.get("conversationId") or conv_id)
            if ok and _extract_conv_id(ext.url) in {"", deleted_id}:
                state.session.reset()
                state.session.pending_handoff_brief = ""
                ext.url = str(resp.get("url") or "https://gemini.google.com/app")
        snap = state.snapshot()
        if ok:
            await state.broadcast_companion({"type": "STATE", "state": snap})
        return JSONResponse({"ok": ok, "result": resp, "state": snap}, status_code=200 if ok else 502)

    @app.post("/api/session/handoff")
    async def api_handoff() -> JSONResponse:
        ext = state.get_active_extension()
        if not ext:
            raise HTTPException(status_code=503, detail="Extension not connected.")
        if state.turn_lock.locked():
            raise HTTPException(status_code=429, detail="Busy generating another turn.")
        srv = sys.modules["bridge.server"]
        async with state.turn_lock:
            ok, summary_or_err, handoff_path = await perform_handoff(state, ext, srv.execute_web_turn)
        return JSONResponse({"ok": ok, "summary": summary_or_err if ok else "", "error": "" if ok else summary_or_err, "handoff_path": handoff_path, "state": state.snapshot()})

    @app.post("/api/callback")
    async def api_callback(request: Request) -> JSONResponse:
        verify_api_auth(request)
        try:
            body = await request.json()
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid JSON body.")
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="JSON body must be an object.")
        return await run_directed_callback(state, sys.modules["bridge.server"].execute_web_turn, body)
