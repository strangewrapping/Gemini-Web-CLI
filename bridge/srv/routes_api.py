"""Control-plane REST endpoints (/api/health, /api/state, /api/config, profiles, models, sessions, browser)."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from bridge.constants import (
    DEFAULT_HARD_WARN_TOKENS,
    VALID_PERMISSION_MODES,
    compute_soft_warn_tokens,
    parse_context_window_tokens,
)
from bridge.features.updater import MIN_EXTENSION_VERSION, is_extension_outdated
from bridge.i18n import get_language, t

from .browser_vis import _control_linux_browser_visibility, _control_macos_browser_visibility, _control_windows_browser_visibility
from .config_helpers import _srv_path, persist_config as save_config
from .lease import _trigger_graceful_shutdown
from .state import SessionMetrics
from .ws_extension import build_health_payload

logger = logging.getLogger("gemini_bridge")
_PROFILE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,32}$")


def register_api_routes(app: FastAPI, state: Any, verify_api_auth: Any) -> None:
    @app.get("/api/health")
    async def api_health() -> JSONResponse:
        return JSONResponse(build_health_payload(state))

    @app.post("/api/shutdown")
    async def api_shutdown(request: Request) -> JSONResponse:
        verify_api_auth(request)
        force = False
        try:
            raw_body = await request.body()
            if raw_body and raw_body.strip():
                parsed = json.loads(raw_body.decode("utf-8"))
                if isinstance(parsed, dict):
                    force = bool(parsed.get("force", False))
        except Exception:
            pass
        if state.turn_lock.locked() and not force:
            raise HTTPException(status_code=409, detail="Bridge is busy generating a turn.")
        _trigger_graceful_shutdown(state)
        return JSONResponse({"ok": True, "pid": os.getpid(), "shutting_down": True})

    @app.post("/api/extension/reload")
    async def api_reload_extension() -> JSONResponse:
        ext = state.get_active_extension()
        if not ext:
            raise HTTPException(status_code=503, detail="No Gemini browser extension connected.")
        old_cid, old_ver = ext.client_id, ext.version
        try:
            resp = await state.send_ext_request(ext, {"type": "RELOAD_EXTENSION"}, timeout_s=5.0)
        except Exception as exc:
            return JSONResponse({"ok": False, "reloaded": False, "reconnected": False, "old_version": old_ver, "new_version": "", "error": t("srv.ext.reload_timeout", lang=get_language(state.config), exc=exc)})
        if not resp.get("ok"):
            return JSONResponse({"ok": False, "reloaded": False, "reconnected": False, "old_version": old_ver, "new_version": "", "error": str(resp.get("error") or "Extension rejected reload request.")})

        deadline = time.monotonic() + 10.0
        reconnected = None
        while time.monotonic() < deadline:
            await asyncio.sleep(0.2)
            cur = state.get_active_extension()
            if cur is not None and cur.client_id != old_cid and cur.version and cur.version != "unknown":
                reconnected = cur
                break
        if reconnected is not None:
            await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
            return JSONResponse({"ok": True, "reloaded": True, "reconnected": True, "old_version": old_ver, "new_version": reconnected.version, "extension_outdated": is_extension_outdated(reconnected.version, MIN_EXTENSION_VERSION)})
        return JSONResponse({"ok": True, "reloaded": True, "reconnected": False, "old_version": old_ver, "new_version": "", "error": t("srv.ext.reload_wait", lang=get_language(state.config))})

    @app.get("/api/state")
    async def api_state() -> JSONResponse:
        return JSONResponse(state.snapshot())

    @app.post("/api/config")
    async def api_update_config(request: Request) -> JSONResponse:
        patch = await request.json()
        if not isinstance(patch, dict):
            raise HTTPException(status_code=400, detail="Expected JSON object.")
        for section in ("mcp_prefix", "media", "auto_vision", "stream", "context_guard", "ui"):
            if section in patch and isinstance(patch[section], dict):
                cur = dict(state.config.get(section) or {})
                cur.update(patch[section])
                if section == "mcp_prefix":
                    if "enabled" in cur:
                        cur["enabled"] = bool(cur["enabled"])
                if section == "auto_vision":
                    if "enabled" in cur:
                        cur["enabled"] = bool(cur["enabled"])
                    if "auto_interrupt" in cur:
                        cur["auto_interrupt"] = bool(cur["auto_interrupt"])
                    if "max_hops" in cur:
                        try:
                            cur["max_hops"] = max(1, min(8, int(cur["max_hops"])))
                        except Exception:
                            cur["max_hops"] = 3
                    if "collect_window_s" in cur:
                        try:
                            cur["collect_window_s"] = round(max(0.2, min(5.0, float(cur["collect_window_s"]))), 2)
                        except Exception:
                            cur["collect_window_s"] = 1.2
                    if "extra_roots" in cur:
                        raw_er = cur["extra_roots"]
                        cur["extra_roots"] = [str(p).strip() for p in raw_er if str(p or "").strip()] if isinstance(raw_er, list) else []
                if section == "context_guard":
                    raw_cg = patch["context_guard"]
                    if "hard_warn_tokens" in raw_cg:
                        parsed_hard = parse_context_window_tokens(raw_cg["hard_warn_tokens"])
                        cur["hard_warn_tokens"] = parsed_hard if parsed_hard is not None else DEFAULT_HARD_WARN_TOKENS
                        if "soft_warn_tokens" not in raw_cg:
                            cur["soft_warn_tokens"] = compute_soft_warn_tokens(cur["hard_warn_tokens"])
                    if "auto_handoff_threshold_pct" in cur:
                        try:
                            cur["auto_handoff_threshold_pct"] = max(30, min(95, int(cur["auto_handoff_threshold_pct"])))
                        except Exception:
                            cur["auto_handoff_threshold_pct"] = 60
                    if "retain_recent_pct" in cur:
                        try:
                            cur["retain_recent_pct"] = max(0, min(40, int(cur["retain_recent_pct"])))
                        except Exception:
                            cur["retain_recent_pct"] = 15
                    for bkey in ("auto_handoff", "archive_old_chat", "delete_old_chat_after_handoff", "auto_resume_last_chat"):
                        if bkey in cur:
                            cur[bkey] = bool(cur[bkey])
                state.config[section] = cur
        if "gemini_mode" in patch and str(patch["gemini_mode"]).lower() in {"chat", "task", "keep"}:
            state.config["gemini_mode"] = str(patch["gemini_mode"]).lower()
        if "mcp_prefix" in patch:
            pid = state.active_profile_id()
            items = (state.config.get("profiles") or {}).get("items") or {}
            if pid in items and isinstance(items[pid], dict):
                if "app_name" in patch["mcp_prefix"]:
                    items[pid]["mcp_app_name"] = patch["mcp_prefix"]["app_name"]
                if "chip_query" in patch["mcp_prefix"]:
                    items[pid]["chip_query"] = patch["mcp_prefix"]["chip_query"]
        save_config(state.config)
        snap = state.snapshot()
        await state.broadcast_companion({"type": "STATE", "state": snap})
        return JSONResponse(snap)

    @app.post("/api/profiles/add")
    async def api_add_profile(request: Request) -> JSONResponse:
        body = await request.json()
        raw_id = str(body.get("id") or "").strip()
        if not raw_id or not _PROFILE_ID_RE.match(raw_id):
            raise HTTPException(status_code=400, detail="Profile ID must match ^[a-zA-Z0-9_-]{1,32}$.")
        pdir = _srv_path("PROFILES_DIR", state._default_root / "profiles")
        profiles = state.config.setdefault("profiles", {"root_dir": str(pdir), "active": "default", "items": {}})
        mcp = state.config.get("mcp_prefix") or {}
        profiles.setdefault("items", {})[raw_id] = {
            "label": str(body.get("label") or raw_id).strip() or raw_id,
            "mcp_app_name": str(body.get("mcp_app_name") or mcp.get("app_name") or "Local Shell Mcp"),
            "chip_query": str(body.get("chip_query") or mcp.get("chip_query") or "Local"),
        }
        (pdir / raw_id).mkdir(parents=True, exist_ok=True)
        save_config(state.config)
        snap = state.snapshot()
        await state.broadcast_companion({"type": "STATE", "state": snap})
        return JSONResponse(snap)

    @app.post("/api/profiles/delete")
    async def api_delete_profile(request: Request) -> JSONResponse:
        body = await request.json()
        raw_id = str(body.get("id") or "").strip()
        if not raw_id or not _PROFILE_ID_RE.match(raw_id):
            raise HTTPException(status_code=400, detail="Profile ID must match ^[a-zA-Z0-9_-]{1,32}$.")
        if raw_id.lower() == "default":
            raise HTTPException(status_code=400, detail="Cannot delete default profile.")
        pdir = _srv_path("PROFILES_DIR", state._default_root / "profiles")
        profiles = state.config.setdefault("profiles", {"root_dir": str(pdir), "active": "default", "items": {}})
        items = profiles.setdefault("items", {})
        for k in [k for k in list(items.keys()) if str(k).lower() == raw_id.lower()]:
            items.pop(k, None)
        if str(profiles.get("active") or "").strip().lower() == raw_id.lower():
            profiles["active"] = "default"
        save_config(state.config)
        snap = state.snapshot()
        await state.broadcast_companion({"type": "STATE", "state": snap})
        return JSONResponse({"ok": True, "deleted": raw_id, "state": snap})

    @app.post("/api/profiles/switch")
    async def api_switch_profile(request: Request) -> JSONResponse:
        body = await request.json()
        profile_id = str(body.get("id") or "").strip()
        launch_browser = bool(body.get("launch", True))
        if state.turn_lock.locked():
            raise HTTPException(status_code=409, detail="Wait for the current response before switching accounts.")
        profiles = state.config.get("profiles") or {}
        if profile_id not in (profiles.get("items") or {}):
            raise HTTPException(status_code=404, detail=f"Unknown profile '{profile_id}'.")
        if profile_id != state.active_profile_id():
            state.session = SessionMetrics()
        profiles["active"] = profile_id
        state.config["profiles"] = profiles
        root = _srv_path("PROJECT_ROOT", state._default_root)
        pdir = _srv_path("PROFILES_DIR", state._default_root / "profiles")
        (pdir / profile_id).mkdir(parents=True, exist_ok=True)
        save_config(state.config)

        launched = False
        if launch_browser:
            if sys.platform == "darwin" or sys.platform.startswith("linux"):
                sub = "mac" if sys.platform == "darwin" else "linux"
                script = root / "scripts" / sub / "switch-profile.sh"
                if script.exists():
                    try:
                        subprocess.Popen(["bash", str(script), "--profile", profile_id, "--skip-config-write"], cwd=str(root), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                        launched = True
                    except Exception as exc:
                        logger.warning("Failed to launch switch-profile.sh: %s", exc)
            else:
                script = root / "scripts" / "Switch-Profile.ps1"
                if script.exists():
                    try:
                        subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Profile", profile_id, "-SkipConfigWrite"], cwd=str(root), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                        launched = True
                    except Exception as exc:
                        logger.warning("Failed to launch Switch-Profile.ps1: %s", exc)
        snap = state.snapshot()
        await state.broadcast_companion({"type": "STATE", "state": snap})
        return JSONResponse({"ok": True, "launched": launched, "state": snap})

    @app.post("/api/models/list")
    async def api_list_models() -> JSONResponse:
        ext = state.get_active_extension()
        if not ext:
            raise HTTPException(status_code=503, detail="Extension not connected.")
        resp = await state.send_ext_request(ext, {"type": "LIST_MODELS"}, timeout_s=15.0)
        return JSONResponse({"ok": True, "result": resp, "state": state.snapshot()})

    @app.post("/api/models/switch")
    async def api_switch_model(request: Request) -> JSONResponse:
        ext = state.get_active_extension()
        if not ext:
            raise HTTPException(status_code=503, detail="Extension not connected.")
        target = str((await request.json()).get("target") or "").strip()
        if not target:
            raise HTTPException(status_code=400, detail="Missing target model name.")
        resp = await state.send_ext_request(ext, {"type": "SWITCH_MODEL", "target": target}, timeout_s=15.0)
        return JSONResponse({"ok": bool(resp.get("switched")), "result": resp, "state": state.snapshot()})

    @app.post("/api/thinking/switch")
    async def api_switch_thinking(request: Request) -> JSONResponse:
        ext = state.get_active_extension()
        if not ext:
            raise HTTPException(status_code=503, detail="Extension not connected.")
        body = await request.json() if request.headers.get("content-length") else {}
        target = str(body.get("target") or "").strip()
        resp = await state.send_ext_request(ext, {"type": "SWITCH_THINKING", "target": target}, timeout_s=15.0)
        if resp.get("ok") and target:
            saved_lvl = str(resp.get("thinkingLevel") or target).strip().lower()
            if saved_lvl:
                ext.thinking_level = saved_lvl
                state.config["thinking_level"] = saved_lvl
                save_config(state.config)
                await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
        return JSONResponse({"ok": bool(resp.get("ok")), "result": resp, "state": state.snapshot()})

    @app.post("/api/mode/switch")
    async def api_switch_chat_mode(request: Request) -> JSONResponse:
        ext = state.get_active_extension()
        if not ext:
            raise HTTPException(status_code=503, detail="Extension not connected.")
        target = str((await request.json()).get("target") or "").strip().lower()
        if target not in {"chat", "task"}:
            raise HTTPException(status_code=400, detail="Mode must be 'chat' or 'task'.")
        resp = await state.send_ext_request(ext, {"type": "SWITCH_CHAT_MODE", "target": target}, timeout_s=12.0)
        if resp.get("ok"):
            ext.chat_mode = str(resp.get("chatMode") or target.title())
            state.config["gemini_mode"] = target
            save_config(state.config)
            await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
        return JSONResponse({"ok": bool(resp.get("ok")), "result": resp, "state": state.snapshot()})

    @app.post("/api/permission")
    async def api_set_permission_mode(request: Request) -> JSONResponse:
        mode = str((await request.json()).get("mode") or "").strip().lower()
        if mode not in VALID_PERMISSION_MODES:
            raise HTTPException(status_code=400, detail="Permission mode must be 'readonly', 'ask', or 'auto'.")
        state.config["permission_mode"] = mode
        if mode == "readonly":
            state.config.setdefault("mcp_prefix", {})["mode"] = "manual"
        save_config(state.config)
        ext = state.get_active_extension()
        ext_resp: Dict[str, Any] = {"ok": True, "mode": mode}
        if ext is not None:
            try:
                ext_resp = await state.send_ext_request(ext, {"type": "SET_PERMISSION_MODE", "mode": mode}, timeout_s=10.0)
            except Exception as exc:
                ext_resp = {"ok": False, "error": str(exc)}
        snap = state.snapshot()
        await state.broadcast_companion({"type": "STATE", "state": snap})
        return JSONResponse({"ok": True, "mode": mode, "result": ext_resp, "state": snap})

    @app.post("/api/tool/approve")
    async def api_approve_tool(request: Request) -> JSONResponse:
        ext = state.get_active_extension()
        if not ext:
            raise HTTPException(status_code=503, detail="Extension not connected.")
        action = str((await request.json()).get("action") or "").strip().lower()
        if action not in {"allow_once", "always_allow", "deny"}:
            raise HTTPException(status_code=400, detail="Action must be 'allow_once', 'always_allow', or 'deny'.")
        resp = await state.send_ext_request(ext, {"type": "RESOLVE_APPROVAL", "action": action}, timeout_s=10.0)
        return JSONResponse({"ok": bool(resp.get("ok")), "result": resp})

    @app.post("/api/browser/visibility")
    async def api_browser_visibility(request: Request) -> JSONResponse:
        body = await request.json() if request.headers.get("content-length") else {}
        action = str(body.get("action") or "toggle").lower()
        if action not in {"hide", "show", "toggle"}:
            raise HTTPException(status_code=400, detail="action must be hide, show, or toggle")
        pdir = _srv_path("PROFILES_DIR", state._default_root / "profiles")
        configured_root = str((state.config.get("profiles") or {}).get("root_dir") or "").strip()
        profile_dir = str(((Path(configured_root) if configured_root else pdir) / state.active_profile_id()).resolve())
        if sys.platform == "darwin":
            return JSONResponse(await asyncio.to_thread(_control_macos_browser_visibility, state, profile_dir, action))
        if sys.platform.startswith("linux"):
            return JSONResponse(await asyncio.to_thread(_control_linux_browser_visibility, profile_dir, action))
        if os.name != "nt":
            return JSONResponse({"ok": False, "windows": 0, "hidden": False, "error": "Window visibility control is supported on Windows, macOS, and Linux (X11) only."})
        res = await asyncio.to_thread(_control_windows_browser_visibility, profile_dir, action)
        if res.get("ok"):
            state.browser_hidden = bool(res.get("hidden"))
            await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
        return JSONResponse(res)

    @app.post("/api/turn/stop")
    async def api_stop_turn() -> JSONResponse:
        ext = state.get_active_extension()
        state.stop_in_progress = True
        try:
            for tid, q in list(state.active_turn_queues.items()):
                try:
                    await q.put({"type": "TURN_ERROR", "turnId": tid, "code": "interrupted", "error": "Interrupted by user"})
                except Exception:
                    pass
            clicked = False
            denied = False
            confirmed_cancel = False
            stopped = True
            if ext is not None:
                try:
                    sr = await state.send_ext_request(ext, {"type": "STOP_TURN"}, timeout_s=10.0)
                    clicked = bool(sr.get("clickedStop"))
                    denied = bool(sr.get("deniedApproval"))
                    confirmed_cancel = bool(sr.get("confirmedCancelDialog"))
                    stopped = bool(sr.get("stopped", True))
                except Exception:
                    pass
            return JSONResponse({
                "ok": True,
                "clicked_stop": clicked,
                "denied_approval": denied,
                "confirmed_cancel_dialog": confirmed_cancel,
                "stopped": stopped,
            })
        finally:
            state.stop_in_progress = False

    @app.post("/api/debug/dom")
    async def api_debug_dom(request: Request) -> JSONResponse:
        ext = state.get_active_extension()
        if not ext:
            raise HTTPException(status_code=503, detail="Extension not connected.")
        body = await request.json() if request.headers.get("content-length") else {}
        return JSONResponse(await state.send_ext_request(ext, {"type": "INSPECT_DOM", "action": body.get("action", "summary")}, timeout_s=15.0))

    @app.post("/api/usage/refresh")
    async def api_refresh_usage() -> JSONResponse:
        ext = state.get_active_extension()
        if not ext:
            raise HTTPException(status_code=503, detail="Extension not connected.")
        resp = await state.send_ext_request(ext, {"type": "FETCH_OFFICIAL_USAGE"}, timeout_s=35.0)
        return JSONResponse({"ok": True, "official_usage": resp, "state": state.snapshot()})
