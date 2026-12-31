"""Post-connect startup synchronization (auto-resume, permission/mode/thinking/models/usage)."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any

from bridge.constants import DEFAULT_HARD_WARN_TOKENS, VALID_PERMISSION_MODES

from .config_helpers import _extract_conv_id
from .handoff import _build_preview_from_messages, _fetch_conversation_preview, _sync_session_from_extracted
from .mcp_health import is_mcp_enabled, probe_mcp_web_chip
from .state import ExtensionConnection

logger = logging.getLogger("gemini_bridge")


def get_dom_sync_idle(state: Any) -> asyncio.Event:
    """Return an asyncio.Event set when no startup DOM-mutating sync step is in flight."""
    ev = getattr(state, "_dom_sync_idle", None)
    if not isinstance(ev, asyncio.Event):
        ev = asyncio.Event()
        ev.set()
        setattr(state, "_dom_sync_idle", ev)
    return ev


async def wait_dom_sync_idle(state: Any, timeout_s: float = 3.5) -> None:
    """Wait briefly for any in-flight startup DOM menu interaction to finish before SEND_PROMPT."""
    ev = get_dom_sync_idle(state)
    if ev.is_set():
        return
    try:
        await asyncio.wait_for(ev.wait(), timeout=timeout_s)
    except asyncio.TimeoutError:
        pass


async def _run_dom_sync(state: Any, coro: Any) -> Any:
    ev = get_dom_sync_idle(state)
    ev.clear()
    try:
        return await coro
    finally:
        ev.set()


async def initial_post_connect_sync(state: Any, c: ExtensionConnection) -> None:
    policy = state.get_context_guard_policy()
    pid = c.profile_id or state.active_profile_id()
    last_sess = state.get_last_session(pid)
    want_direct_resume = bool(
        policy["auto_resume_last_chat"] and not state._auto_resume_attempted
        and not state.session.pending_handoff_brief and last_sess and (last_sess.get("conv_id") or last_sess.get("url"))
    )
    for _ in range(8):
        await asyncio.sleep(0.25)
        if c.client_id not in state.extensions:
            return
        if c.url or c.editor_ready:
            break

    def _compute_ctx_pct() -> int:
        cg_x = state.config.get("context_guard") or {}
        t_card_x = int(cg_x.get("est_tokens_per_tool_card") or 2000)
        hard_x = max(1, int(cg_x.get("hard_warn_tokens") or DEFAULT_HARD_WARN_TOKENS))
        p = min(100, int(round(state.session.total_est_tokens(t_card_x) / hard_x * 100)))
        return 1 if (state.session.turn_count > 0 and p == 0) else p

    if c.url and _extract_conv_id(c.url):
        for _ in range(25):
            if c.client_id not in state.extensions:
                return
            if c.editor_ready:
                break
            await asyncio.sleep(0.35)
        if not state.last_resumed_session and c.client_id in state.extensions and not state.turn_lock.locked():
            try:
                ext_tr = await state.send_ext_request(c, {"type": "EXTRACT_CONVERSATION"}, timeout_s=10.0)
                if isinstance(ext_tr, dict) and ext_tr.get("ok"):
                    _sync_session_from_extracted(state, ext_tr)
                    raw_t = str(ext_tr.get("title") or "").strip()
                    saved_t = str((last_sess or {}).get("title") or "").strip()
                    looks_id = bool(raw_t and re.fullmatch(r"[0-9a-f]{12,}", raw_t, re.I))
                    title_now = saved_t if (looks_id and saved_t) else (raw_t or saved_t or _extract_conv_id(c.url))
                    preview_items = _build_preview_from_messages(ext_tr.get("messages"), limit=4)
                    state.record_last_session(
                        pid, c.url, title_now,
                        turns=state.session.turn_count, ctx_pct=_compute_ctx_pct(), preview=preview_items,
                        est_in=state.session.est_input_tokens, est_out=state.session.est_output_tokens,
                        tool_cards=state.session.tool_card_count,
                    )
                    state.last_resumed_session = {"ok": True, "title": title_now, "url": c.url, "turns": state.session.turn_count, "preview": preview_items, "ts": time.time()}
                    state._auto_resume_attempted = True
                    await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
            except Exception as exc:
                logger.debug("Fast-path initial conversation extract skipped: %s", exc)
    elif (
        policy["auto_resume_last_chat"] and not state._auto_resume_attempted and not state.session.pending_handoff_brief
        and c.client_id in state.extensions and not state.turn_lock.locked() and (not c.url or c.url.rstrip("/").endswith("/app"))
    ):
        if not want_direct_resume:
            for _ in range(20):
                if c.client_id not in state.extensions:
                    return
                if c.editor_ready:
                    break
                await asyncio.sleep(0.35)
        resume_target = str((last_sess or {}).get("conv_id") or (last_sess or {}).get("url") or "").strip() or "1"
        for r_attempt in range(3):
            if c.client_id not in state.extensions or state.turn_lock.locked() or (c.url and _extract_conv_id(c.url)):
                break
            try:
                if resume_target == "1" or r_attempt > 0:
                    try:
                        await state.send_ext_request(c, {"type": "LIST_CONVERSATIONS"}, timeout_s=12.0)
                    except Exception:
                        pass
                r_resp = await state.send_ext_request(c, {"type": "OPEN_CONVERSATION", "target": resume_target}, timeout_s=22.0)
                if not (r_resp and r_resp.get("ok")) and resume_target != "1":
                    r_resp = await state.send_ext_request(c, {"type": "OPEN_CONVERSATION", "target": "1"}, timeout_s=22.0)
                if r_resp and r_resp.get("ok"):
                    item = r_resp.get("item") or {}
                    state.session.reset()
                    resumed_url = str(item.get("url") or c.url or "")
                    if resumed_url and hasattr(state, "restore_session_metrics_for_conv"):
                        state.restore_session_metrics_for_conv(pid, resumed_url)
                    ctx_stats = r_resp.get("contextStats")
                    if isinstance(ctx_stats, dict) and int(ctx_stats.get("turns") or 0) > 0:
                        state.session.turn_count = max(state.session.turn_count, int(ctx_stats.get("turns") or 0))
                        state.session.est_input_tokens = max(state.session.est_input_tokens, int(ctx_stats.get("estInTokens") or 0))
                        state.session.est_output_tokens = max(state.session.est_output_tokens, int(ctx_stats.get("estOutTokens") or 0))
                        state.session.tool_card_count = max(state.session.tool_card_count, int(ctx_stats.get("toolCards") or 0))
                    raw_t = str(item.get("title") or "").strip()
                    saved_t = str((last_sess or {}).get("title") or "").strip()
                    looks_id = bool(raw_t and re.fullmatch(r"[0-9a-f]{12,}", raw_t, re.I))
                    resumed_title = saved_t if (looks_id and saved_t and not re.fullmatch(r"[0-9a-f]{12,}", saved_t, re.I)) else (raw_t or saved_t or "最近会话")
                    preview_items = await _fetch_conversation_preview(state, c, limit=4, ctx_stats=ctx_stats)
                    if resumed_url:
                        c.url = resumed_url
                        state.record_last_session(
                            pid, resumed_url, resumed_title,
                            turns=state.session.turn_count, ctx_pct=_compute_ctx_pct(), preview=preview_items,
                            est_in=state.session.est_input_tokens, est_out=state.session.est_output_tokens,
                            tool_cards=state.session.tool_card_count,
                        )
                    state.last_resumed_session = {"ok": True, "title": resumed_title, "url": resumed_url, "turns": state.session.turn_count, "preview": preview_items, "ts": time.time()}
                    state._auto_resume_attempted = True
                    await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
                    break
            except Exception as exc:
                logger.debug("Auto-resume attempt %d skipped: %s", r_attempt + 1, exc)
            await asyncio.sleep(1.8)
    else:
        for _ in range(25):
            if c.client_id not in state.extensions:
                return
            if c.editor_ready:
                break
            await asyncio.sleep(0.35)

    desired_perm = str(state.config.get("permission_mode") or "ask").lower()
    if desired_perm in VALID_PERMISSION_MODES and c.client_id in state.extensions:
        try:
            await state.send_ext_request(c, {"type": "SET_PERMISSION_MODE", "mode": desired_perm}, timeout_s=8.0)
        except Exception:
            pass

    desired_mode = str(state.config.get("gemini_mode") or "task").lower()
    if desired_mode in {"chat", "task"} and c.chat_mode.lower() != desired_mode and not state.turn_lock.locked() and (not c.url or c.url.rstrip("/").endswith("/app")):
        for _ in range(4):
            if c.client_id not in state.extensions or state.turn_lock.locked() or c.chat_mode.lower() == desired_mode:
                break
            try:
                resp = await _run_dom_sync(state, state.send_ext_request(c, {"type": "SWITCH_CHAT_MODE", "target": desired_mode}, timeout_s=12.0))
                if resp and resp.get("ok"):
                    c.chat_mode = str(resp.get("chatMode") or desired_mode.title())
                    await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
                    break
            except Exception:
                pass
            await asyncio.sleep(1.2)

    desired_model = str(state.config.get("preferred_model") or "").strip()
    if desired_model and c.client_id in state.extensions and not state.turn_lock.locked():
        cur_m_low = (c.active_model or "").strip().lower()
        want_m_low = desired_model.lower()
        if want_m_low not in cur_m_low and cur_m_low != want_m_low:
            try:
                sm_resp = await _run_dom_sync(state, state.send_ext_request(c, {"type": "SWITCH_MODEL", "target": desired_model}, timeout_s=15.0))
                if isinstance(sm_resp, dict) and sm_resp.get("switched"):
                    if sm_resp.get("activeModel"):
                        c.active_model = str(sm_resp["activeModel"])
                    if "thinkingLevel" in sm_resp:
                        c.thinking_level = str(sm_resp.get("thinkingLevel") or "")
                    await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
            except Exception:
                pass

    desired_think = str(state.config.get("thinking_level") or "").strip().lower()
    if desired_think in {"low", "medium", "high", "auto"} and desired_mode == "chat" and c.client_id in state.extensions and not state.turn_lock.locked():
        try:
            t_resp = await _run_dom_sync(state, state.send_ext_request(c, {"type": "SWITCH_THINKING", "target": desired_think}, timeout_s=12.0))
            if isinstance(t_resp, dict):
                if t_resp.get("activeModel"):
                    c.active_model = str(t_resp["activeModel"])
                if "thinkingLevel" in t_resp:
                    c.thinking_level = str(t_resp.get("thinkingLevel") or "")
                await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
        except Exception:
            pass

    if c.client_id in state.extensions and not c.available_models and not state.turn_lock.locked():
        try:
            m_resp = await _run_dom_sync(state, state.send_ext_request(c, {"type": "LIST_MODELS"}, timeout_s=15.0))
            if isinstance(m_resp, dict):
                if isinstance(m_resp.get("models"), list) and m_resp["models"]:
                    c.available_models = [str(x) for x in m_resp["models"] if str(x).strip()]
                if m_resp.get("activeModel"):
                    c.active_model = str(m_resp["activeModel"])
                if m_resp.get("thinkingLevel"):
                    c.thinking_level = str(m_resp["thinkingLevel"])
                await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
        except Exception:
            pass

    if is_mcp_enabled(state) and c.client_id in state.extensions and c.editor_ready and not state.turn_lock.locked():
        try:
            p_resp = await _run_dom_sync(state, probe_mcp_web_chip(state, c, timeout_s=6.0))
            if isinstance(p_resp, dict) and p_resp.get("ok") and not p_resp.get("skipped"):
                await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
        except Exception:
            pass

    await asyncio.sleep(1.5)
    if not bool((state.config.get("usage") or {}).get("auto_sync_enabled", True)) or c.client_id not in state.extensions:
        return
    existing_u = state.official_usage.get(pid)
    if isinstance(existing_u, dict) and (existing_u.get("currentPct") is not None or existing_u.get("weeklyPct") is not None):
        return
    for u_attempt in range(2):
        if c.client_id not in state.extensions or state.turn_lock.locked():
            return
        try:
            u_resp = await state.send_ext_request(c, {"type": "FETCH_OFFICIAL_USAGE"}, timeout_s=38.0)
            if isinstance(u_resp, dict) and (u_resp.get("currentPct") is not None or u_resp.get("weeklyPct") is not None):
                state.official_usage[pid] = u_resp
                await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
                return
        except Exception:
            pass
        if u_attempt == 0:
            await asyncio.sleep(4.0)
