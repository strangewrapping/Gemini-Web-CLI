"""In-memory BridgeState, ExtensionConnection, SessionMetrics, and usage/session persistence."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import WebSocket

from bridge.constants import DEFAULT_HARD_WARN_TOKENS
from bridge.features.updater import APP_VERSION as BRIDGE_VERSION, MIN_EXTENSION_VERSION, is_extension_outdated
from bridge.media_store import MediaStore

from .config_helpers import _srv_path, load_config, load_or_create_token
from .session_store import (
    bind_session_conversation as _bind_session_conversation_impl,
    clear_pending_handoff as _clear_pending_handoff_impl,
    get_conversation_workspace as _get_conversation_workspace_impl,
    get_last_session as _get_last_session_impl,
    load_pending_handoff as _load_pending_handoff_impl,
    record_last_session as _record_last_session_impl,
    restore_session_metrics_for_conv as _restore_session_metrics_impl,
    save_pending_handoff as _save_pending_handoff_impl,
)

logger = logging.getLogger("gemini_bridge")


@dataclass
class ExtensionConnection:
    ws: WebSocket
    client_id: str
    profile_id: str
    connected_at: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)
    version: str = ""
    tab_id: Optional[int] = None
    url: str = ""
    active_model: str = ""
    thinking_level: str = ""
    available_models: List[str] = field(default_factory=list)
    available_thinking_levels: List[str] = field(default_factory=list)
    chat_mode: str = ""
    aa_stats: Dict[str, Any] = field(default_factory=lambda: {"totalClicks": 0, "todayClicks": 0})
    editor_ready: bool = False
    page_healthy: bool = True
    page_issue: str = ""
    page_issue_detail: str = ""
    capabilities: Dict[str, Any] = field(default_factory=dict)


@dataclass
class SessionMetrics:
    conv_id: str = ""
    turn_count: int = 0
    tool_card_count: int = 0
    est_input_tokens: int = 0
    est_output_tokens: int = 0
    live_input_tokens: int = 0
    live_output_tokens: int = 0
    live_tool_units: int = 0
    pending_handoff_brief: str = ""
    last_handoff_path: str = ""
    last_handoff_meta: Dict[str, Any] = field(default_factory=dict)
    last_failed_prompt: str = ""
    last_error: str = ""
    vision_protocol_injected: bool = False

    def total_est_tokens(self, tokens_per_tool: int = 2000, *, include_live: bool = True) -> int:
        settled = self.est_input_tokens + self.est_output_tokens + self.tool_card_count * tokens_per_tool
        if not include_live:
            return settled
        return settled + self.live_input_tokens + self.live_output_tokens + self.live_tool_units * tokens_per_tool

    def clear_live_turn(self) -> None:
        self.live_input_tokens = 0
        self.live_output_tokens = 0
        self.live_tool_units = 0

    def reset(self) -> None:
        self.conv_id = ""
        self.turn_count = 0
        self.tool_card_count = 0
        self.est_input_tokens = 0
        self.est_output_tokens = 0
        self.clear_live_turn()
        self.last_error = ""
        self.vision_protocol_injected = False


class BridgeState:
    def __init__(self, project_root: Path) -> None:
        self._default_root = project_root
        self.token: str = load_or_create_token(project_root / "secrets.json")
        self.config: Dict[str, Any] = load_config(project_root / "config.json", project_root / "profiles")
        media_host = str(self.config.get("host") or "127.0.0.1")
        media_port = int(self.config.get("port") or 18765)
        self.media_store = MediaStore(project_root / "media", base_http_url=f"http://{media_host}:{media_port}")
        self.turn_lock = asyncio.Lock()
        self.turn_lock_owner: Optional[Dict[str, Any]] = None
        self.stop_in_progress: bool = False
        self.extensions: Dict[str, ExtensionConnection] = {}
        self.companions: List[WebSocket] = []
        self.session = SessionMetrics()
        self.active_turn_queues: Dict[str, asyncio.Queue[Dict[str, Any]]] = {}
        self.pending_requests: Dict[str, asyncio.Future[Dict[str, Any]]] = {}
        self.official_usage: Dict[str, Dict[str, Any]] = {}
        self.quota_notices: Dict[str, Dict[str, Any]] = {}
        self.started_at: float = time.time()
        self.browser_hidden: bool = True
        self.last_resumed_session: Optional[Dict[str, Any]] = None
        self._auto_resume_attempted: bool = False
        self.shutdown_requested: bool = False
        self.uvicorn_server: Any = None
        self.shutdown_callback: Any = None
        self._load_pending_handoff()

    def get_context_guard_policy(self) -> Dict[str, Any]:
        cg = self.config.get("context_guard") if isinstance(self.config.get("context_guard"), dict) else {}
        try:
            thr = max(30, min(95, int(cg.get("auto_handoff_threshold_pct", 60))))
        except Exception:
            thr = 60
        try:
            retain = max(0, min(40, int(cg.get("retain_recent_pct", 15))))
        except Exception:
            retain = 15
        return {
            "auto_handoff": bool(cg.get("auto_handoff", True)),
            "auto_handoff_threshold_pct": thr,
            "retain_recent_pct": retain,
            "archive_old_chat": bool(cg.get("archive_old_chat", True)),
            "delete_old_chat_after_handoff": bool(cg.get("delete_old_chat_after_handoff", False)),
            "auto_resume_last_chat": bool(cg.get("auto_resume_last_chat", True)),
        }

    def _load_pending_handoff(self) -> None:
        _load_pending_handoff_impl(self)

    def save_pending_handoff(self) -> None:
        _save_pending_handoff_impl(self)

    def clear_pending_handoff(self) -> None:
        _clear_pending_handoff_impl(self)

    def record_last_session(
        self,
        profile_id: str,
        url: str,
        title: str = "",
        *,
        turns: Optional[int] = None,
        ctx_pct: Optional[int] = None,
        preview: Optional[List[Dict[str, str]]] = None,
        est_in: Optional[int] = None,
        est_out: Optional[int] = None,
        tool_cards: Optional[int] = None,
        workspace_root: Optional[str] = None,
    ) -> None:
        _record_last_session_impl(
            self, profile_id, url, title,
            turns=turns, ctx_pct=ctx_pct, preview=preview,
            est_in=est_in, est_out=est_out, tool_cards=tool_cards,
            workspace_root=workspace_root,
        )

    def get_last_session(self, profile_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        return _get_last_session_impl(self, profile_id)

    def get_conversation_workspace(self, profile_id: Optional[str], url_or_conv_id: str) -> str:
        return _get_conversation_workspace_impl(self, profile_id, url_or_conv_id)

    def bind_session_conversation(
        self, url_or_conv_id: str, *, profile_id: Optional[str] = None, restore: bool = True
    ) -> bool:
        return _bind_session_conversation_impl(self, url_or_conv_id, profile_id=profile_id, restore=restore)

    def restore_session_metrics_for_conv(self, profile_id: Optional[str], url_or_conv_id: str) -> bool:
        return _restore_session_metrics_impl(self, profile_id, url_or_conv_id)

    def reset_conversation_state(self, *, reason: str = "new_conversation", clear_handoff: bool = False) -> None:
        """Single entry point to reset session metrics and mark MCP cold on conversation transitions."""
        self.session.reset()
        if clear_handoff:
            self.clear_pending_handoff()
        try:
            from .mcp_health import mark_mcp_cold_for_new_chat
            mark_mcp_cold_for_new_chat(self, reason=reason)
        except Exception:
            pass

    def active_profile_id(self) -> str:
        return str((self.config.get("profiles") or {}).get("active") or "default")

    def get_active_extension(self) -> Optional[ExtensionConnection]:
        if not self.extensions:
            return None
        target_profile = self.active_profile_id()
        matching = [c for c in self.extensions.values() if c.profile_id == target_profile]
        if not matching:
            return None
        matching.sort(key=lambda c: (getattr(c, "page_healthy", True), c.editor_ready, bool(c.url), c.last_seen), reverse=True)
        return matching[0]

    def resolve_prefix_settings(self) -> Dict[str, Any]:
        mcp = dict(self.config.get("mcp_prefix") or {})
        items = (self.config.get("profiles") or {}).get("items") or {}
        prof = items.get(self.active_profile_id()) or {}
        if prof.get("mcp_app_name"):
            mcp["app_name"] = prof["mcp_app_name"]
            mcp["fallback_plain_prefix"] = f"@{prof['mcp_app_name']} "
        if prof.get("chip_query"):
            mcp["chip_query"] = prof["chip_query"]
        return mcp

    def record_usage_event(self, profile_id: str, model_label: str, tool_cards: int, est_in: int, est_out: int) -> None:
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "profile_id": profile_id or "default",
            "model_label": model_label or "Unknown",
            "turns": 1,
            "tool_cards": int(tool_cards),
            "est_in_tokens": int(est_in),
            "est_out_tokens": int(est_out),
        }
        ledger = _srv_path("USAGE_LEDGER_PATH", self._default_root / "logs" / "usage.jsonl")
        try:
            with ledger.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception as exc:
            logger.warning("Failed to append usage.jsonl: %s", exc)

    def summarize_usage(self, profile_id: Optional[str] = None) -> Dict[str, Any]:
        pid = profile_id or self.active_profile_id()
        now_utc = datetime.now(timezone.utc)
        cutoff_5h = now_utc - timedelta(hours=5)
        today_local = datetime.now().date()
        rolling_5h: Dict[str, Any] = {"turns": 0, "tool_cards": 0, "est_tokens": 0, "by_model": {}}
        today: Dict[str, Any] = {"turns": 0, "tool_cards": 0, "est_tokens": 0, "by_model": {}}
        ledger = _srv_path("USAGE_LEDGER_PATH", self._default_root / "logs" / "usage.jsonl")
        if ledger.exists():
            try:
                for line in ledger.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    ev = json.loads(line)
                    if ev.get("profile_id") != pid or not ev.get("ts"):
                        continue
                    dt = datetime.fromisoformat(str(ev["ts"]).replace("Z", "+00:00"))
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    model = ev.get("model_label") or "Unknown"
                    turns, tools = int(ev.get("turns") or 1), int(ev.get("tool_cards") or 0)
                    toks = int(ev.get("est_in_tokens") or 0) + int(ev.get("est_out_tokens") or 0)
                    if dt >= cutoff_5h:
                        rolling_5h["turns"] += turns
                        rolling_5h["tool_cards"] += tools
                        rolling_5h["est_tokens"] += toks
                        bm = rolling_5h["by_model"].setdefault(model, {"turns": 0, "tool_cards": 0, "est_tokens": 0})
                        bm["turns"] += turns
                        bm["tool_cards"] += tools
                        bm["est_tokens"] += toks
                    if dt.astimezone().date() == today_local:
                        today["turns"] += turns
                        today["tool_cards"] += tools
                        today["est_tokens"] += toks
                        bm2 = today["by_model"].setdefault(model, {"turns": 0, "tool_cards": 0, "est_tokens": 0})
                        bm2["turns"] += turns
                        bm2["tool_cards"] += tools
                        bm2["est_tokens"] += toks
            except Exception as exc:
                logger.warning("Usage ledger read error: %s", exc)
        return {
            "profile_id": pid,
            "official": self.official_usage.get(pid),
            "quota_notice": self.quota_notices.get(pid),
            "rolling_5h": rolling_5h,
            "today": today,
        }

    def snapshot(self) -> Dict[str, Any]:
        ext = self.get_active_extension()
        cg = self.config.get("context_guard") or {}
        policy = self.get_context_guard_policy()
        t_per_card = int(cg.get("est_tokens_per_tool_card") or 2000)
        est_total = self.session.total_est_tokens(t_per_card, include_live=True)
        soft_tok, hard_tok = int(cg.get("soft_warn_tokens") or 120000), int(cg.get("hard_warn_tokens") or DEFAULT_HARD_WARN_TOKENS)
        soft_turns, hard_turns = int(cg.get("soft_warn_turns") or 30), int(cg.get("hard_warn_turns") or 60)
        ctx_pct = min(100, int(round(est_total / max(1, hard_tok) * 100)))
        if (self.session.turn_count > 0 or (self.turn_lock.locked() and est_total > 0)) and ctx_pct == 0:
            ctx_pct = 1
        thr_pct = int(policy["auto_handoff_threshold_pct"])
        level = "ok"
        if self.session.turn_count >= hard_turns or est_total >= hard_tok or ctx_pct >= thr_pct:
            level = "hard" if (self.session.turn_count >= hard_turns or est_total >= hard_tok or ctx_pct >= max(thr_pct + 15, 85)) else "soft"
        elif self.session.turn_count >= soft_turns or est_total >= soft_tok:
            level = "soft"

        return {
            "ok": True,
            "pid": os.getpid(),
            "bridge_version": BRIDGE_VERSION,
            "capabilities": {
                "guarded_mcp_turn": True, "inline_images": True, "lease_watchdog": True,
                "shutdown_api": True, "rename_conversation": True, "delete_conversation": True,
                "auto_vision": True,
            },
            "min_extension_version": MIN_EXTENSION_VERSION,
            "extension_outdated": bool(ext and is_extension_outdated(ext.version, MIN_EXTENSION_VERSION)),
            "uptime_s": int(time.time() - self.started_at),
            "browser_hidden": self.browser_hidden,
            "active_profile": self.active_profile_id(),
            "extension_connected": ext is not None,
            "connected_extensions": [
                {
                    "client_id": c.client_id, "profile_id": c.profile_id, "url": c.url,
                    "active_model": c.active_model, "editor_ready": c.editor_ready,
                    "page_healthy": getattr(c, "page_healthy", True),
                    "page_issue": getattr(c, "page_issue", ""),
                    "page_issue_detail": getattr(c, "page_issue_detail", ""),
                }
                for c in self.extensions.values()
            ],
            "extension": (
                {
                    "client_id": ext.client_id, "profile_id": ext.profile_id, "version": ext.version,
                    "tab_id": ext.tab_id, "url": ext.url, "active_model": ext.active_model,
                    "thinking_level": ext.thinking_level, "available_models": ext.available_models,
                    "available_thinking_levels": ext.available_thinking_levels, "chat_mode": ext.chat_mode,
                    "aa_stats": ext.aa_stats, "editor_ready": ext.editor_ready,
                    "page_healthy": getattr(ext, "page_healthy", True),
                    "page_issue": getattr(ext, "page_issue", ""),
                    "page_issue_detail": getattr(ext, "page_issue_detail", ""),
                }
                if ext else None
            ),
            "config": self.config,
            "session": {
                "turn_count": self.session.turn_count, "tool_card_count": self.session.tool_card_count,
                "est_input_tokens": self.session.est_input_tokens, "est_output_tokens": self.session.est_output_tokens,
                "est_total_tokens": est_total, "context_pct": ctx_pct, "guard_level": level,
                "soft_warn_turns": soft_turns, "soft_warn_tokens": soft_tok,
                "hard_warn_turns": hard_turns, "hard_warn_tokens": hard_tok,
                **policy,
                "has_pending_handoff": bool(self.session.pending_handoff_brief),
                "last_handoff_path": self.session.last_handoff_path,
                "last_handoff_meta": self.session.last_handoff_meta,
                "last_resumed_session": self.last_resumed_session,
                "last_session": self.get_last_session(),
                "last_error": self.session.last_error,
                "busy": bool(self.turn_lock.locked() or self.stop_in_progress),
                "lock_owner": self.turn_lock_owner,
            },
            "usage": self.summarize_usage(),
            "mcp": self._mcp_snapshot_safe(),
            "media_count": len(self.media_store.list_media()),
        }

    def _mcp_snapshot_safe(self) -> Dict[str, Any]:
        try:
            from .mcp_health import get_mcp_link_status
            return get_mcp_link_status(self, probe_http=False)
        except Exception:
            return {"configured": False, "enabled": True, "state": "none", "checks": {}}

    async def broadcast_companion(self, payload: Dict[str, Any]) -> None:
        if not self.companions:
            return
        dead: List[WebSocket] = []
        raw = json.dumps(payload, ensure_ascii=False)
        for ws in list(self.companions):
            try:
                await ws.send_text(raw)
            except Exception:
                dead.append(ws)
        for ws in dead:
            if ws in self.companions:
                self.companions.remove(ws)

    async def send_ext_request(self, ext: ExtensionConnection, message: Dict[str, Any], timeout_s: float = 25.0) -> Dict[str, Any]:
        req_id = "req_" + uuid.uuid4().hex[:10]
        message["requestId"] = req_id
        fut: asyncio.Future[Dict[str, Any]] = asyncio.get_running_loop().create_future()
        self.pending_requests[req_id] = fut
        try:
            logger.info("WS -> ext (%s): type=%s req=%s", ext.client_id, message.get("type"), req_id)
            await ext.ws.send_text(json.dumps(message, ensure_ascii=False))
            return await asyncio.wait_for(fut, timeout=timeout_s)
        finally:
            self.pending_requests.pop(req_id, None)
