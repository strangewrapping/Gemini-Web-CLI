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

from bridge.features.updater import APP_VERSION as BRIDGE_VERSION, MIN_EXTENSION_VERSION, is_extension_outdated, read_cached_update_status
from bridge.media_store import MediaStore

from .config_helpers import _extract_conv_id, _sanitize_title_text, load_config, load_or_create_token

logger = logging.getLogger("gemini_bridge")


def _srv_path(attr: str, fallback: Path) -> Path:
    mod = sys.modules.get("bridge.server")
    val = getattr(mod, attr, None) if mod is not None else None
    return Path(val) if val is not None else fallback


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
    turn_count: int = 0
    tool_card_count: int = 0
    est_input_tokens: int = 0
    est_output_tokens: int = 0
    pending_handoff_brief: str = ""
    last_handoff_path: str = ""
    last_handoff_meta: Dict[str, Any] = field(default_factory=dict)
    last_failed_prompt: str = ""
    last_error: str = ""

    def total_est_tokens(self, tokens_per_tool: int = 2000) -> int:
        return self.est_input_tokens + self.est_output_tokens + self.tool_card_count * tokens_per_tool

    def reset(self) -> None:
        self.turn_count = 0
        self.tool_card_count = 0
        self.est_input_tokens = 0
        self.est_output_tokens = 0
        self.last_error = ""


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
        p = _srv_path("PENDING_HANDOFF_PATH", self._default_root / "logs" / "pending_handoff.json")
        if not p.exists():
            return
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and raw.get("profile_id") == self.active_profile_id():
                brief = str(raw.get("brief") or "").strip()
                if brief:
                    self.session.pending_handoff_brief = brief
                    self.session.last_handoff_path = str(raw.get("handoff_path") or "")
                    if isinstance(raw.get("meta"), dict):
                        self.session.last_handoff_meta = dict(raw["meta"])
        except Exception:
            pass

    def save_pending_handoff(self) -> None:
        p = _srv_path("PENDING_HANDOFF_PATH", self._default_root / "logs" / "pending_handoff.json")
        try:
            if self.session.pending_handoff_brief:
                p.write_text(
                    json.dumps(
                        {
                            "profile_id": self.active_profile_id(),
                            "brief": self.session.pending_handoff_brief,
                            "handoff_path": self.session.last_handoff_path,
                            "meta": self.session.last_handoff_meta,
                            "updated_at": datetime.now().isoformat(timespec="seconds"),
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                    + "\n",
                    encoding="utf-8",
                )
            elif p.exists():
                p.unlink(missing_ok=True)
        except Exception as exc:
            logger.debug("Failed to persist pending handoff: %s", exc)

    def clear_pending_handoff(self) -> None:
        self.session.pending_handoff_brief = ""
        p = _srv_path("PENDING_HANDOFF_PATH", self._default_root / "logs" / "pending_handoff.json")
        try:
            if p.exists():
                p.unlink(missing_ok=True)
        except Exception:
            pass

    def record_last_session(
        self,
        profile_id: str,
        url: str,
        title: str = "",
        *,
        turns: Optional[int] = None,
        ctx_pct: Optional[int] = None,
        preview: Optional[List[Dict[str, str]]] = None,
    ) -> None:
        cid = _extract_conv_id(url)
        if not cid:
            return
        pid = (profile_id or self.active_profile_id() or "default").strip()
        last_p = _srv_path("LAST_SESSION_PATH", self._default_root / "logs" / "last_session.json")
        try:
            data: Dict[str, Any] = {}
            if last_p.exists():
                loaded = json.loads(last_p.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    data = loaded
            prev = data.get(pid) if isinstance(data.get(pid), dict) else {}
            same_conv = prev.get("conv_id") == cid
            clean_title = _sanitize_title_text(title, max_len=96) if title else (str(prev.get("title") or "") if same_conv else "")
            final_turns = int(turns) if turns is not None else (int(prev.get("turns") or 0) if same_conv else 0)
            final_pct = int(ctx_pct) if ctx_pct is not None else (int(prev.get("ctx_pct") or 0) if same_conv else 0)
            if preview is not None:
                final_preview = list(preview)[-4:]
            elif same_conv and isinstance(prev.get("preview"), list):
                final_preview = list(prev["preview"])[-4:]
            else:
                final_preview = []
            data[pid] = {
                "conv_id": cid, "url": str(url).strip(), "title": clean_title,
                "turns": final_turns, "ctx_pct": final_pct, "preview": final_preview,
                "updated_at": datetime.now().isoformat(timespec="seconds"),
            }
            last_p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except Exception as exc:
            logger.debug("Failed to record last session: %s", exc)

    def get_last_session(self, profile_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        pid = (profile_id or self.active_profile_id() or "default").strip()
        last_p = _srv_path("LAST_SESSION_PATH", self._default_root / "logs" / "last_session.json")
        if not last_p.exists():
            return None
        try:
            loaded = json.loads(last_p.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and isinstance(loaded.get(pid), dict):
                entry = loaded[pid]
                if entry.get("conv_id") or entry.get("url"):
                    return dict(entry)
        except Exception:
            pass
        return None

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
        est_total = self.session.total_est_tokens(t_per_card)
        soft_tok, hard_tok = int(cg.get("soft_warn_tokens") or 120000), int(cg.get("hard_warn_tokens") or 250000)
        soft_turns, hard_turns = int(cg.get("soft_warn_turns") or 30), int(cg.get("hard_warn_turns") or 60)
        ctx_pct = min(100, int(round(est_total / max(1, hard_tok) * 100)))
        if self.session.turn_count > 0 and ctx_pct == 0:
            ctx_pct = 1
        thr_pct = int(policy["auto_handoff_threshold_pct"])
        level = "ok"
        if self.session.turn_count >= hard_turns or est_total >= hard_tok or ctx_pct >= thr_pct:
            level = "hard" if (self.session.turn_count >= hard_turns or est_total >= hard_tok or ctx_pct >= max(thr_pct + 15, 85)) else "soft"
        elif self.session.turn_count >= soft_turns or est_total >= soft_tok:
            level = "soft"

        root = _srv_path("PROJECT_ROOT", self._default_root)
        cached_update = read_cached_update_status(root, current_version=BRIDGE_VERSION, config=self.config)
        return {
            "ok": True,
            "pid": os.getpid(),
            "bridge_version": BRIDGE_VERSION,
            "capabilities": {
                "guarded_mcp_turn": True, "inline_images": True, "lease_watchdog": True,
                "shutdown_api": True, "rename_conversation": True, "delete_conversation": True,
            },
            "min_extension_version": MIN_EXTENSION_VERSION,
            "extension_outdated": bool(ext and is_extension_outdated(ext.version, MIN_EXTENSION_VERSION)),
            "update": cached_update.to_dict() if cached_update else None,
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
                "busy": self.turn_lock.locked(),
                "lock_owner": self.turn_lock_owner,
            },
            "usage": self.summarize_usage(),
            "media_count": len(self.media_store.list_media()),
        }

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
