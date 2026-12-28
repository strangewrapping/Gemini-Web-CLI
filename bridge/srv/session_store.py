"""Persistent session context metrics and pending-handoff storage per profile & conversation."""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config_helpers import _extract_conv_id, _sanitize_title_text

logger = logging.getLogger("gemini_bridge")
_MAX_CONV_METRICS = 40


def _srv_path(attr: str, fallback: Path) -> Path:
    mod = sys.modules.get("bridge.server")
    val = getattr(mod, attr, None) if mod is not None else None
    return Path(val) if val is not None else fallback


def _load_last_session_doc(state: Any) -> tuple[Path, Dict[str, Any]]:
    last_p = _srv_path("LAST_SESSION_PATH", state._default_root / "logs" / "last_session.json")
    data: Dict[str, Any] = {}
    if last_p.exists():
        try:
            loaded = json.loads(last_p.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except Exception:
            pass
    return last_p, data


def _extract_cid_loose(url_or_id: str) -> str:
    raw = str(url_or_id or "").strip()
    if not raw:
        return ""
    cid = _extract_conv_id(raw)
    if cid:
        return cid
    if "/" not in raw and len(raw) >= 6:
        return raw
    return ""


def load_pending_handoff(state: Any) -> None:
    p = _srv_path("PENDING_HANDOFF_PATH", state._default_root / "logs" / "pending_handoff.json")
    if not p.exists():
        return
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and raw.get("profile_id") == state.active_profile_id():
            brief = str(raw.get("brief") or "").strip()
            if brief:
                state.session.pending_handoff_brief = brief
                state.session.last_handoff_path = str(raw.get("handoff_path") or "")
                if isinstance(raw.get("meta"), dict):
                    state.session.last_handoff_meta = dict(raw["meta"])
    except Exception:
        pass


def save_pending_handoff(state: Any) -> None:
    p = _srv_path("PENDING_HANDOFF_PATH", state._default_root / "logs" / "pending_handoff.json")
    try:
        if state.session.pending_handoff_brief:
            p.write_text(
                json.dumps(
                    {
                        "profile_id": state.active_profile_id(),
                        "brief": state.session.pending_handoff_brief,
                        "handoff_path": state.session.last_handoff_path,
                        "meta": state.session.last_handoff_meta,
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


def clear_pending_handoff(state: Any) -> None:
    state.session.pending_handoff_brief = ""
    p = _srv_path("PENDING_HANDOFF_PATH", state._default_root / "logs" / "pending_handoff.json")
    try:
        if p.exists():
            p.unlink(missing_ok=True)
    except Exception:
        pass


def record_last_session(
    state: Any,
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
    cid = _extract_conv_id(url)
    if not cid:
        return
    pid = (profile_id or state.active_profile_id() or "default").strip()
    last_p, data = _load_last_session_doc(state)
    try:
        prev = data.get(pid) if isinstance(data.get(pid), dict) else {}
        same_conv = prev.get("conv_id") == cid
        cm_map = data.get("_conv_metrics") if isinstance(data.get("_conv_metrics"), dict) else {}
        cm_key = f"{pid}:{cid}"
        prev_cm = cm_map.get(cm_key) if isinstance(cm_map.get(cm_key), dict) else {}

        base_turns = max(int(prev_cm.get("turns") or 0), int(prev.get("turns") or 0) if same_conv else 0)
        base_pct = max(int(prev_cm.get("ctx_pct") or 0), int(prev.get("ctx_pct") or 0) if same_conv else 0)
        base_in = max(int(prev_cm.get("est_in_tokens") or 0), int(prev.get("est_in_tokens") or 0) if same_conv else 0)
        base_out = max(int(prev_cm.get("est_out_tokens") or 0), int(prev.get("est_out_tokens") or 0) if same_conv else 0)
        base_cards = max(int(prev_cm.get("tool_card_count") or 0), int(prev.get("tool_card_count") or 0) if same_conv else 0)

        final_turns = max(base_turns, int(turns or 0)) if turns is not None else base_turns
        final_in = max(base_in, int(est_in or 0)) if est_in is not None else base_in
        final_out = max(base_out, int(est_out or 0)) if est_out is not None else base_out
        final_cards = max(base_cards, int(tool_cards or 0)) if tool_cards is not None else base_cards
        final_pct = max(base_pct, int(ctx_pct or 0)) if ctx_pct is not None else base_pct

        clean_title = _sanitize_title_text(title, max_len=96) if title else (str(prev.get("title") or "") if same_conv else "")
        if preview is not None:
            final_preview = list(preview)[-4:]
        elif same_conv and isinstance(prev.get("preview"), list):
            final_preview = list(prev["preview"])[-4:]
        else:
            final_preview = []

        ws_clean = str(workspace_root or "").strip() or str(prev_cm.get("workspace_root") or (prev.get("workspace_root") if same_conv else "") or "").strip()
        now_iso = datetime.now().isoformat(timespec="seconds")
        data[pid] = {
            "conv_id": cid,
            "url": str(url).strip(),
            "title": clean_title,
            "turns": final_turns,
            "ctx_pct": final_pct,
            "est_in_tokens": final_in,
            "est_out_tokens": final_out,
            "tool_card_count": final_cards,
            "preview": final_preview,
            "workspace_root": ws_clean,
            "updated_at": now_iso,
        }
        cm_map[cm_key] = {
            "turns": final_turns,
            "ctx_pct": final_pct,
            "est_in_tokens": final_in,
            "est_out_tokens": final_out,
            "tool_card_count": final_cards,
            "workspace_root": ws_clean,
            "updated_at": now_iso,
        }
        if len(cm_map) > _MAX_CONV_METRICS:
            ordered = sorted(cm_map.items(), key=lambda kv: str((kv[1] or {}).get("updated_at") or ""), reverse=True)
            cm_map = dict(ordered[:_MAX_CONV_METRICS])
        data["_conv_metrics"] = cm_map
        last_p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except Exception as exc:
        logger.debug("Failed to record last session: %s", exc)


def get_last_session(state: Any, profile_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    pid = (profile_id or state.active_profile_id() or "default").strip()
    _, data = _load_last_session_doc(state)
    entry = data.get(pid)
    if isinstance(entry, dict) and (entry.get("conv_id") or entry.get("url")):
        return dict(entry)
    return None


def get_conversation_workspace(state: Any, profile_id: Optional[str], url_or_conv_id: str) -> str:
    cid = _extract_cid_loose(url_or_conv_id)
    if not cid:
        return ""
    pid = (profile_id or state.active_profile_id() or "default").strip()
    _, data = _load_last_session_doc(state)
    cm_map = data.get("_conv_metrics") if isinstance(data.get("_conv_metrics"), dict) else {}
    saved = cm_map.get(f"{pid}:{cid}")
    if isinstance(saved, dict) and str(saved.get("workspace_root") or "").strip():
        return str(saved["workspace_root"]).strip()
    prof_entry = data.get(pid) if isinstance(data.get(pid), dict) else None
    if prof_entry and prof_entry.get("conv_id") == cid:
        return str(prof_entry.get("workspace_root") or "").strip()
    return ""


def bind_session_conversation(
    state: Any,
    url_or_conv_id: str,
    *,
    profile_id: Optional[str] = None,
    restore: bool = True,
) -> bool:
    """Ensure state.session strictly tracks url_or_conv_id; reset whenever switching away from another conv."""
    new_cid = _extract_cid_loose(url_or_conv_id)
    cur_cid = str(getattr(state.session, "conv_id", "") or "").strip()
    if not new_cid:
        if cur_cid:
            state.session.reset()
        return False
    if cur_cid and cur_cid != new_cid:
        state.session.reset()
    state.session.conv_id = new_cid
    if restore:
        return restore_session_metrics_for_conv(state, profile_id, new_cid)
    return False


def restore_session_metrics_for_conv(state: Any, profile_id: Optional[str], url_or_conv_id: str) -> bool:
    """Restore persisted token/turn/tool-card counters for a conversation (guards against DOM virtualization)."""
    cid = _extract_cid_loose(url_or_conv_id)
    if not cid:
        return False
    cur_cid = str(getattr(state.session, "conv_id", "") or "").strip()
    if cur_cid and cur_cid != cid:
        state.session.reset()
    state.session.conv_id = cid
    pid = (profile_id or state.active_profile_id() or "default").strip()
    _, data = _load_last_session_doc(state)
    cm_map = data.get("_conv_metrics") if isinstance(data.get("_conv_metrics"), dict) else {}
    saved = cm_map.get(f"{pid}:{cid}")
    if not isinstance(saved, dict):
        prof_entry = data.get(pid) if isinstance(data.get(pid), dict) else None
        if prof_entry and prof_entry.get("conv_id") == cid:
            saved = prof_entry
        else:
            return False

    s_turns = int(saved.get("turns") or 0)
    s_in = int(saved.get("est_in_tokens") or 0)
    s_out = int(saved.get("est_out_tokens") or 0)
    s_cards = int(saved.get("tool_card_count") or 0)
    s_pct = int(saved.get("ctx_pct") or 0)

    if s_in == 0 and s_out == 0 and s_cards == 0 and s_pct > 0:
        cg = state.config.get("context_guard") if isinstance(state.config.get("context_guard"), dict) else {}
        hard_tok = max(1, int(cg.get("hard_warn_tokens") or 250000))
        floor_tok = int(round(s_pct * hard_tok / 100.0))
        s_in = int(floor_tok * 0.35)
        s_out = max(0, floor_tok - s_in)

    if s_turns <= 0 and s_in <= 0 and s_out <= 0 and s_cards <= 0:
        return False

    state.session.turn_count = max(state.session.turn_count, s_turns)
    state.session.est_input_tokens = max(state.session.est_input_tokens, s_in)
    state.session.est_output_tokens = max(state.session.est_output_tokens, s_out)
    state.session.tool_card_count = max(state.session.tool_card_count, s_cards)
    return True
