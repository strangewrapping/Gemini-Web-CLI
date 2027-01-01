"""Session, conversation lifecycle (new/rename/delete/handoff), and directed callback REST routes."""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from bridge.constants import get_lsm_standalone_root
from bridge.features.callback import run_directed_callback

from .companion_pin import _control_linux_companion_pin, _control_windows_companion_pin
from .config_helpers import _RESERVED_APP_SEGMENTS, _extract_conv_id, _format_title_prefix, _sanitize_title_text, persist_config
from .handoff import perform_handoff, restore_new_chat_preferences
from .mcp_health import clear_web_mcp_probe, get_mcp_link_status, probe_mcp_web_chip


def register_session_routes(app: FastAPI, state: Any, verify_api_auth: Any) -> None:
    @app.get("/api/mcp/status")
    async def api_mcp_status(force: bool = False, cwd: str = "") -> JSONResponse:
        mcp_st = await asyncio.to_thread(get_mcp_link_status, state, probe_http=True, force_probe=force, cli_cwd=cwd)
        return JSONResponse({"ok": True, "mcp": mcp_st})

    @app.post("/api/mcp/probe")
    async def api_mcp_probe(request: Request) -> JSONResponse:
        body: Dict[str, Any] = {}
        try:
            raw_body = await request.body()
            if raw_body and raw_body.strip():
                pb = json.loads(raw_body.decode("utf-8"))
                if isinstance(pb, dict):
                    body = pb
        except Exception:
            pass
        cli_cwd = str(body.get("cwd") or "").strip()
        ext = state.get_active_extension()
        probe_res: Dict[str, Any]
        if ext is None:
            probe_res = {"ok": False, "skipped": True, "reason": "extension_offline"}
        elif state.turn_lock.locked():
            probe_res = {"ok": False, "skipped": True, "reason": "busy"}
        else:
            probe_res = await probe_mcp_web_chip(state, ext, timeout_s=8.0)
        mcp_st = get_mcp_link_status(state, probe_http=True, force_probe=True, cli_cwd=cli_cwd)
        snap = state.snapshot()
        snap["mcp"] = mcp_st
        await state.broadcast_companion({"type": "STATE", "state": snap})
        return JSONResponse({"ok": True, "probe": probe_res, "mcp": mcp_st, "state": snap})

    @app.post("/api/mcp/restart")
    async def api_mcp_restart(request: Request) -> JSONResponse:
        from bridge.features.lsm_workspace import _run_ps1_quiet, _safe_error_tail, is_safe_lsm_workspace

        body: Dict[str, Any] = {}
        try:
            raw_body = await request.body()
            if raw_body and raw_body.strip():
                pb = json.loads(raw_body.decode("utf-8"))
                if isinstance(pb, dict):
                    body = pb
        except Exception:
            pass
        lsm_base = get_lsm_standalone_root() or Path(r"D:\LSM-Standalone")
        start_ps1 = lsm_base / "Start-Solo-MCP.ps1"
        if not start_ps1.is_file():
            return JSONResponse({"ok": False, "error": f"未找到 {start_ps1}"}, status_code=404)
        target_str = str(body.get("cwd") or "").strip()
        if not target_str:
            last_ws = lsm_base / "last-workspace.json"
            if last_ws.is_file():
                try:
                    target_str = str((json.loads(last_ws.read_text(encoding="utf-8")) or {}).get("workspace_root") or "").strip()
                except Exception:
                    target_str = ""
        if not target_str:
            target_str = str(Path.cwd())
        target_path = Path(target_str).expanduser()
        if not target_path.is_dir():
            return JSONResponse({"ok": False, "error": f"目录不存在: {target_path}"}, status_code=400)
        if not is_safe_lsm_workspace(target_path):
            return JSONResponse({"ok": False, "error": f"目录受安全护栏保护，禁止作为 LSM 可写根: {target_path}"}, status_code=400)
        try:
            proc = await asyncio.to_thread(
                _run_ps1_quiet,
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(start_ps1), "-Root", str(target_path.resolve()), "-Compact"],
                60,
            )
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)
        if proc.returncode != 0:
            return JSONResponse({"ok": False, "error": _safe_error_tail(proc) or f"Exit code {proc.returncode}"}, status_code=500)
        clear_web_mcp_probe(state)
        ext = state.get_active_extension()
        if ext is not None and not state.turn_lock.locked():
            await probe_mcp_web_chip(state, ext, timeout_s=6.0)
        mcp_st = get_mcp_link_status(state, probe_http=True, force_probe=True, cli_cwd=str(target_path.resolve()))
        snap = state.snapshot()
        snap["mcp"] = mcp_st
        await state.broadcast_companion({"type": "STATE", "state": snap})
        return JSONResponse({"ok": True, "mcp": mcp_st, "state": snap})

    @app.post("/api/companion/pin")
    async def api_companion_pin(request: Request) -> JSONResponse:
        body: Dict[str, Any] = {}
        try:
            raw_body = await request.body()
            if raw_body and raw_body.strip():
                pb = json.loads(raw_body.decode("utf-8"))
                if isinstance(pb, dict):
                    body = pb
        except Exception:
            pass
        action = str(body.get("action") or "toggle").strip().lower()
        if action not in {"pin", "unpin", "toggle", "status"}:
            raise HTTPException(status_code=400, detail="action must be pin, unpin, toggle, or status")
        srv_mod = sys.modules.get("bridge.server")
        pdir = Path(getattr(srv_mod, "PROFILES_DIR", state._default_root / "profiles"))
        configured_root = str((state.config.get("profiles") or {}).get("root_dir") or "").strip()
        companion_dir = str(((Path(configured_root) if configured_root else pdir) / "_companion").resolve())
        if os.name == "nt":
            res = await asyncio.to_thread(_control_windows_companion_pin, companion_dir, action)
        elif sys.platform.startswith("linux"):
            res = await asyncio.to_thread(_control_linux_companion_pin, companion_dir, action)
        else:
            res = {"ok": False, "windows": 0, "pinned": False, "error": "当前操作系统暂不支持强制置顶浏览器窗口。"}
        if res.get("ok") and action != "status":
            ui_cfg = dict(state.config.get("ui") or {})
            ui_cfg["companion_pinned"] = bool(res.get("pinned"))
            state.config["ui"] = ui_cfg
            persist_config(state.config)
            await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
        return JSONResponse(res)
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
            if resp.get("chatMode"):
                ext.chat_mode = str(resp["chatMode"])
            if resp.get("ok") and ("thinkingLevel" in resp or "activeModel" in resp or "chatMode" in resp):
                await restore_new_chat_preferences(state, ext)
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
