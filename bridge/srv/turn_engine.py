"""Low-level web turn execution, reflow tail reconciliation, and post-turn lifecycle hooks."""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import time
import uuid
from pathlib import Path
from typing import Any, AsyncGenerator, Dict, List, Optional

from bridge.gemini_sse import estimate_tokens

from .auto_vision import VisionStreamDetector
from .config_helpers import _extract_conv_id
from .mcp_health import count_lsm_tool_calls, is_mcp_enabled, record_web_mcp_probe, should_auto_attach_mcp
from .state import ExtensionConnection

logger = logging.getLogger("gemini_bridge")
_USAGE_SYNC_INFLIGHT = False


def _resolve_prefix_decision(state: Any, override: Optional[bool]) -> tuple[bool, str]:
    """Return (apply_prefix, auto_wake_reason). auto_wake_reason is non-empty only when smart mode auto-attaches."""
    if not is_mcp_enabled(state):
        return False, ""
    if override is not None:
        return override, ""
    mode = str(state.resolve_prefix_settings().get("mode") or "smart").lower()
    if mode == "always":
        return True, ""
    if mode in {"smart", "first_turn"}:
        should_attach, reason = should_auto_attach_mcp(state)
        if should_attach:
            return True, reason
        if mode == "first_turn" and reason == "none":
            return (state.session.turn_count == 0), ""
        return False, ""
    return False, ""


def _should_apply_prefix(state: Any, override: Optional[bool]) -> bool:
    return _resolve_prefix_decision(state, override)[0]


def _compute_turn_context_units(
    dom_cards: int,
    lsm_calls: int,
    thought_steps: int,
    *,
    is_task_mode: bool,
) -> tuple[int, int]:
    """Return (real_mcp_tool_calls, context_tool_units) calibrated for Chat vs Task mode."""
    mcp_tool_calls = max(int(dom_cards or 0), int(lsm_calls or 0))
    steps = max(0, int(thought_steps or 0))
    if is_task_mode:
        # Task mode carries full file reads/writes & hidden reasoning per step (~4K/tool call, ~2K/step)
        context_units = max(mcp_tool_calls * 2, steps)
    else:
        context_units = max(mcp_tool_calls, (steps // 2 if steps >= 6 else 0))
    return mcp_tool_calls, context_units


def _reconcile_final_tail(out_text_acc: str, final_text: str) -> str:
    """Return genuinely unstreamed trailing text without duplicating earlier long reflows."""
    if not final_text:
        return ""
    if not out_text_acc:
        return final_text
    if final_text.startswith(out_text_acc) and len(final_text) > len(out_text_acc):
        return final_text[len(out_text_acc):]
    if final_text == out_text_acc or len(final_text) <= len(out_text_acc):
        return ""

    # 1) Match recent tail anchor near the end of final_text (long-output safe)
    anchor_len = min(48, len(out_text_acc))
    idx_match = final_text.rfind(out_text_acc[-anchor_len:])
    if idx_match != -1:
        tail = final_text[idx_match + anchor_len:]
        if tail and len(tail) < max(600, len(final_text) // 2):
            return tail

    # 2) Small inline formatting reflow (e.g. "abc" -> "abd**e**"): emit suffix after longest common prefix
    lcp = 0
    lim = min(len(out_text_acc), len(final_text))
    while lcp < lim and out_text_acc[lcp] == final_text[lcp]:
        lcp += 1
    if lcp >= 1 and (len(out_text_acc) - lcp) <= 4 and (len(final_text) - lcp) <= 64:
        return final_text[lcp:]
    return ""


async def execute_web_turn(
    state: Any,
    ext: ExtensionConnection,
    prompt_text: str,
    images: List[Dict[str, Any]],
    *,
    apply_prefix: bool,
    new_chat: bool = False,
    model_alias: str = "gemini-web",
    count_in_session: bool = True,
    require_existing_tab: bool = False,
    guarded_mcp: bool = False,
    disallow_attachments: bool = False,
    preferred_mode_override: Optional[str] = None,
    request_id: str = "",
    target_tab_id: Optional[int] = None,
    strict_target_tab: bool = False,
    auto_vision_enabled: bool = False,
    auto_vision_interrupt: bool = True,
    auto_vision_collect_window_s: float = 1.2,
) -> AsyncGenerator[Dict[str, Any], None]:
    """Send a prompt to Gemini Web via extension WS and yield typed events."""
    turn_id = "turn_" + uuid.uuid4().hex[:12]
    q: asyncio.Queue[Dict[str, Any]] = asyncio.Queue()
    state.active_turn_queues[turn_id] = q

    mcp = state.resolve_prefix_settings()
    stream_cfg = state.config.get("stream") or {}
    media_cfg = state.config.get("media") or {}
    timeout_s = float(stream_cfg.get("turn_timeout_s") or 600)
    preferred_mode = str(preferred_mode_override).lower() if preferred_mode_override else str(state.config.get("gemini_mode") or "task").lower()
    payload: Dict[str, Any] = {
        "type": "SEND_PROMPT",
        "turnId": turn_id,
        "requestId": request_id or None,
        "text": prompt_text,
        "images": images,
        "newChat": new_chat,
        "requireExistingTab": bool(require_existing_tab),
        "guardedMcp": bool(guarded_mcp),
        "disallowAttachments": bool(disallow_attachments),
        "settleMs": max(800, int(stream_cfg.get("settle_ms") or 1000)),
        "turnTimeoutS": int(timeout_s),
        "minCapturePx": int(media_cfg.get("min_capture_px") or 128),
        "preferredMode": preferred_mode,
        "permissionMode": str(state.config.get("permission_mode") or "ask").lower(),
        "prefixConfig": {
            "apply": apply_prefix,
            "app_name": mcp.get("app_name", "Local Shell Mcp"),
            "chip_query": mcp.get("chip_query", "Local"),
            "trigger_chip": bool(mcp.get("trigger_chip", True)),
            "strict_chip": bool(mcp.get("strict_chip", True)),
            "fallback_plain_prefix": mcp.get("fallback_plain_prefix", "@Local Shell Mcp "),
            "extra_prefix": mcp.get("extra_prefix", ""),
            "extra_prefix_scope": mcp.get("extra_prefix_scope", "first_turn"),
        },
    }
    if isinstance(target_tab_id, int) and target_tab_id > 0:
        payload["targetTabId"] = target_tab_id
        if strict_target_tab:
            payload["strictTargetTab"] = True

    in_tokens = estimate_tokens(prompt_text) + len(images) * 1024
    out_text_acc = ""
    thought_acc = ""
    lsm_calls_before = count_lsm_tool_calls()
    live_tool_events = 0
    last_live_lsm_poll = 0.0
    cached_lsm_turn_calls = 0
    is_task_mode = (str(getattr(ext, "chat_mode", "") or "").strip().lower() == "task")
    saved_media_recs: List[Dict[str, Any]] = []
    vision_detector = VisionStreamDetector() if auto_vision_enabled else None
    vision_deadline: Optional[float] = None
    vision_hard_deadline: Optional[float] = None
    srv = sys.modules.get("bridge.server")
    open_local_fn = getattr(srv, "open_local_path", None) if srv is not None else None

    def _sync_live_context(*, force_lsm: bool = False) -> None:
        nonlocal last_live_lsm_poll, cached_lsm_turn_calls
        if not count_in_session:
            return
        now_l = time.monotonic()
        if force_lsm or (now_l - last_live_lsm_poll) >= 1.0:
            last_live_lsm_poll = now_l
            cur_lsm = count_lsm_tool_calls()
            cached_lsm_turn_calls = max(0, cur_lsm - lsm_calls_before) if cur_lsm >= lsm_calls_before else cur_lsm
        t_steps = len({ln.strip() for ln in thought_acc.splitlines() if ln.strip()})
        _, live_units = _compute_turn_context_units(
            live_tool_events, cached_lsm_turn_calls, t_steps, is_task_mode=is_task_mode
        )
        state.session.live_input_tokens = in_tokens
        state.session.live_output_tokens = estimate_tokens(out_text_acc) + (estimate_tokens(thought_acc) if thought_acc.strip() else 0)
        state.session.live_tool_units = live_units

    _sync_live_context(force_lsm=False)

    try:
        await ext.ws.send_text(json.dumps(payload, ensure_ascii=False))
        max_total_s = float(
            stream_cfg.get("max_turn_timeout_s")
            or (max(timeout_s * 6.0, 3600.0) if timeout_s >= 30.0 else max(timeout_s * 6.0, 0.5))
        )
        slack_s = 15.0 if timeout_s >= 30.0 else min(0.15, timeout_s * 0.5)
        now_start = time.monotonic()
        last_activity = now_start
        hard_deadline = now_start + max_total_s + slack_s
        last_tick = now_start
        awaiting_approval = False

        while True:
            now_m = time.monotonic()
            if awaiting_approval:
                delta_t = max(0.0, now_m - last_tick)
                last_activity += delta_t
                hard_deadline += delta_t
            last_tick = now_m
            idle_remaining = (last_activity + timeout_s + slack_s) - now_m
            hard_remaining = hard_deadline - now_m
            remaining = min(idle_remaining, hard_remaining)
            if auto_vision_interrupt and vision_detector is not None and vision_deadline is not None and now_m >= vision_deadline:
                try:
                    await state.send_ext_request(ext, {"type": "STOP_TURN"}, timeout_s=6.0)
                except Exception:
                    pass
                drain_end = time.monotonic() + 1.0
                while time.monotonic() < drain_end:
                    try:
                        d_ev = await asyncio.wait_for(q.get(), timeout=min(0.3, max(0.05, drain_end - time.monotonic())))
                    except asyncio.TimeoutError:
                        break
                    d_type = d_ev.get("type")
                    if d_type == "STREAM_DELTA" and d_ev.get("delta"):
                        out_text_acc += str(d_ev["delta"])
                        vision_detector.feed(str(d_ev["delta"]))
                        _sync_live_context()
                        yield {"kind": "delta", "text": d_ev["delta"]}
                    elif d_type in {"TURN_DONE", "TURN_ERROR"}:
                        if d_type == "TURN_DONE" and d_ev.get("finalText"):
                            out_text_acc = str(d_ev["finalText"])
                        break
                lsm_calls_after = count_lsm_tool_calls()
                lsm_turn_calls = (
                    max(0, lsm_calls_after - lsm_calls_before)
                    if lsm_calls_after >= lsm_calls_before
                    else lsm_calls_after
                )
                thought_steps = len({ln.strip() for ln in thought_acc.splitlines() if ln.strip()})
                mcp_tool_calls, context_tool_units = _compute_turn_context_units(
                    live_tool_events, lsm_turn_calls, thought_steps, is_task_mode=is_task_mode
                )
                out_tokens = estimate_tokens(out_text_acc) + (estimate_tokens(thought_acc) if thought_acc.strip() else 0)
                if count_in_session:
                    state.session.clear_live_turn()
                    state.session.turn_count += 1
                    state.session.tool_card_count += context_tool_units
                    state.session.est_input_tokens += in_tokens
                    state.session.est_output_tokens += out_tokens
                    state.session.last_error = ""
                    state.record_usage_event(
                        profile_id=ext.profile_id or state.active_profile_id(),
                        model_label=ext.active_model or model_alias,
                        tool_cards=context_tool_units, est_in=in_tokens, est_out=out_tokens,
                    )
                await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
                yield {
                    "kind": "done",
                    "final_text": out_text_acc,
                    "tool_cards": mcp_tool_calls,
                    "context_tool_units": context_tool_units,
                    "in_tokens": in_tokens,
                    "out_tokens": out_tokens,
                    "source_chips_count": 0,
                    "conversation_url": ext.url or "",
                    "turn_done_url": ext.url or "",
                    "turn_done_tab_id": ext.tab_id,
                    "saved_images": [],
                    "vision_requests": vision_detector.finalize(out_text_acc),
                    "vision_interrupted": True,
                }
                return
            if not awaiting_approval and remaining <= 0:
                state.session.last_failed_prompt = prompt_text
                if hard_remaining <= 0:
                    yield {"kind": "error", "code": "timeout", "error": f"Bridge exceeded max turn duration ({int(max_total_s)}s)."}
                else:
                    yield {"kind": "error", "code": "timeout", "error": f"Bridge stalled with no progress for {int(timeout_s)}s."}
                return
            try:
                wait_slice = 15.0 if awaiting_approval else min(remaining, 15.0)
                if auto_vision_interrupt and vision_deadline is not None:
                    wait_slice = min(wait_slice, max(0.05, vision_deadline - now_m))
                ev = await asyncio.wait_for(q.get(), timeout=max(0.05, wait_slice))
            except asyncio.TimeoutError:
                if ext.client_id not in state.extensions:
                    state.session.last_failed_prompt = prompt_text
                    yield {"kind": "error", "code": "ws_disconnected", "error": "Extension WebSocket disconnected mid-turn."}
                    return
                continue

            ev_type = ev.get("type")
            if ev_type in {"TOOL_EVENT", "TURN_STAGE", "THOUGHT_DELTA", "STREAM_DELTA", "OUTPUT_IMAGES", "OUTPUT_FILES", "CHAT_MODE_CHANGED"}:
                last_activity = time.monotonic()
            if ev_type == "CHAT_MODE_CHANGED":
                if ev.get("chatMode"):
                    ext.chat_mode = str(ev["chatMode"])
                    is_task_mode = (ext.chat_mode.strip().lower() == "task")
                    _sync_live_context(force_lsm=False)
                continue
            if ev_type == "TOOL_EVENT":
                ev_st = str(ev.get("status") or "").lower()
                if ev_st in {"pending_approval", "blocked_readonly"}:
                    awaiting_approval = True
                elif ev_st in {"running", "done"}:
                    awaiting_approval = False
                if ev_st == "done":
                    live_tool_events += 1
                _sync_live_context(force_lsm=True)
                yield {"kind": "tool_event", "event": ev}
            elif ev_type == "TURN_STAGE":
                stg = str(ev.get("stage") or "")
                if stg == "chip_bound":
                    record_web_mcp_probe(state, available=True, detail=str(ev.get("detail") or ""))
                elif stg == "chip_missing":
                    opts = ev.get("visibleOptions") if isinstance(ev.get("visibleOptions"), list) else []
                    record_web_mcp_probe(state, available=False, detail=str(ev.get("detail") or ""), options=opts)
                    await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
                elif stg == "chip_fallback":
                    logger.warning("Turn %s chip fallback: %s", turn_id, ev.get("detail"))
                    yield {"kind": "bridge_notice", "event": ev}
            elif ev_type == "THOUGHT_DELTA":
                awaiting_approval = False
                if ev.get("delta"):
                    thought_acc += str(ev["delta"])
                    _sync_live_context()
                    yield {"kind": "thought", "text": ev["delta"]}
            elif ev_type == "STREAM_DELTA":
                awaiting_approval = False
                if ev.get("delta"):
                    delta_txt = str(ev["delta"])
                    out_text_acc += delta_txt
                    if vision_detector is not None:
                        vision_detector.feed(delta_txt)
                        if vision_detector.should_trigger_stream_interrupt(
                            is_task_mode=is_task_mode,
                            allow_interrupt=auto_vision_interrupt,
                        ):
                            now_v = time.monotonic()
                            collect_w = max(0.2, float(auto_vision_collect_window_s))
                            if vision_deadline is None:
                                vision_deadline = now_v + collect_w
                                vision_hard_deadline = now_v + min(3.5, collect_w + 2.0)
                    _sync_live_context()
                    yield {"kind": "delta", "text": ev["delta"]}
            elif ev_type == "OUTPUT_IMAGES":
                auto_open = bool(media_cfg.get("auto_open_image", False))
                media_items: List[Dict[str, Any]] = []
                for img in ev.get("images") or []:
                    b64 = img.get("dataBase64")
                    if not b64:
                        continue
                    rec = state.media_store.save_base64_image(
                        b64, mime_type=img.get("mimeType") or "image/png", source="gemini", alt=img.get("alt") or "Generated Image"
                    )
                    saved_media_recs.append(rec)
                    if auto_open and callable(open_local_fn):
                        open_local_fn(Path(rec["path"]))
                    await state.broadcast_companion({"type": "MEDIA_ADDED", "item": rec})
                    ev_item: Dict[str, Any] = {
                        "path": str(rec.get("path") or ""),
                        "filename": str(rec.get("filename") or ""),
                        "file_url": str(rec.get("file_url") or ""),
                        "mime_type": str(rec.get("mime_type") or "image/png"),
                        "size_bytes": int(rec.get("size_bytes") or 0),
                        "alt": str(rec.get("alt") or "Generated Image"),
                        "width": int(img.get("width") or 0),
                        "height": int(img.get("height") or 0),
                    }
                    if isinstance(img.get("previewRgb"), dict):
                        ev_item["preview_rgb"] = img["previewRgb"]
                    media_items.append(ev_item)
                if media_items:
                    yield {"kind": "media_output", "event": {"type": "MEDIA_OUTPUT", "items": media_items}}
            elif ev_type == "OUTPUT_FILES":
                file_items: List[Dict[str, Any]] = []
                for f in ev.get("files") or []:
                    if not isinstance(f, dict) or not str(f.get("url") or "").strip():
                        continue
                    file_items.append(
                        {
                            "file_id": str(f.get("fileId") or ""),
                            "filename": str(f.get("filename") or f.get("label") or "attachment"),
                            "ext": str(f.get("ext") or ""),
                            "mime_type": str(f.get("mimeType") or "application/octet-stream"),
                            "url": str(f.get("url") or ""),
                            "size_text": str(f.get("sizeText") or ""),
                            "source_type": str(f.get("sourceType") or "url"),
                            "label": str(f.get("label") or f.get("filename") or "attachment"),
                        }
                    )
                if file_items:
                    yield {"kind": "file_output", "event": {"type": "FILE_OUTPUT", "items": file_items}}
            elif ev_type == "TURN_ERROR":
                code = ev.get("code") or "turn_error"
                err_msg = ev.get("error") or "Unknown Gemini Web error"
                if code == "mcp_web_missing":
                    record_web_mcp_probe(state, available=False, detail=str(err_msg))
                    await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
                state.session.last_failed_prompt = prompt_text
                state.session.last_error = f"[{code}] {err_msg}"
                yield {"kind": "error", "code": code, "error": err_msg, "dispatch_phase": str(ev.get("dispatchPhase") or "")}
                return
            elif ev_type == "TURN_DONE":
                if ev.get("chatMode"):
                    ext.chat_mode = str(ev["chatMode"])
                    is_task_mode = (ext.chat_mode.strip().lower() == "task")
                final_text = ev.get("finalText") or out_text_acc
                dom_tool_cards = int(ev.get("toolCards") or 0)
                lsm_calls_after = count_lsm_tool_calls()
                lsm_turn_calls = (
                    max(0, lsm_calls_after - lsm_calls_before)
                    if lsm_calls_after >= lsm_calls_before
                    else lsm_calls_after
                )
                thought_steps = len({ln.strip() for ln in thought_acc.splitlines() if ln.strip()})
                mcp_tool_calls, context_tool_units = _compute_turn_context_units(
                    max(dom_tool_cards, live_tool_events),
                    lsm_turn_calls,
                    thought_steps,
                    is_task_mode=is_task_mode,
                )
                if ev.get("activeModel"):
                    ext.active_model = str(ev["activeModel"])

                missing_tail = _reconcile_final_tail(out_text_acc, final_text)
                if missing_tail:
                    out_text_acc = final_text
                    yield {"kind": "delta", "text": missing_tail}

                if saved_media_recs:
                    img_lines = ["\n"] + [f"[Generated Image {i}]({r['file_url']})" for i, r in enumerate(saved_media_recs, 1)]
                    yield {"kind": "delta", "text": "\n".join(img_lines) + "\n"}

                out_tokens = estimate_tokens(final_text) + (estimate_tokens(thought_acc) if thought_acc.strip() else 0)
                raw_turn_url = str(ev.get("url") or "").strip()
                if raw_turn_url:
                    ext.url = raw_turn_url
                    if count_in_session and hasattr(state, "bind_session_conversation"):
                        state.bind_session_conversation(raw_turn_url, profile_id=ext.profile_id, restore=True)
                if count_in_session:
                    state.session.clear_live_turn()
                    state.session.turn_count += 1
                    state.session.tool_card_count += context_tool_units
                    state.session.est_input_tokens += in_tokens
                    state.session.est_output_tokens += out_tokens
                    state.session.last_error = ""
                    state.record_usage_event(
                        profile_id=ext.profile_id or state.active_profile_id(),
                        model_label=ext.active_model or model_alias,
                        tool_cards=context_tool_units, est_in=in_tokens, est_out=out_tokens,
                    )

                await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
                raw_tab = ev.get("tabId")
                yield {
                    "kind": "done",
                    "final_text": final_text,
                    "tool_cards": mcp_tool_calls,
                    "context_tool_units": context_tool_units,
                    "in_tokens": in_tokens,
                    "out_tokens": out_tokens,
                    "source_chips_count": int(ev.get("sourceChipsCount") or 0),
                    "conversation_url": raw_turn_url or ext.url or "",
                    "turn_done_url": raw_turn_url,
                    "turn_done_tab_id": raw_tab if isinstance(raw_tab, int) and raw_tab > 0 else None,
                    "saved_images": [
                        {"path": str(r.get("path") or ""), "filename": str(r.get("filename") or ""), "mime_type": str(r.get("mime_type") or "image/png"), "file_url": str(r.get("file_url") or "")}
                        for r in saved_media_recs
                    ],
                    "vision_requests": vision_detector.finalize(final_text) if vision_detector is not None else [],
                    "vision_interrupted": False,
                }
                return
    finally:
        if count_in_session:
            state.session.clear_live_turn()
        state.active_turn_queues.pop(turn_id, None)


async def apply_post_turn_lifecycle(
    state: Any,
    ext: ExtensionConnection,
    *,
    lifecycle_options: Optional[Dict[str, Any]],
    ephemeral_started_fresh: bool,
    pre_turn_conv_id: str,
    post_conv_url: str,
    target_tab_id: Optional[int] = None,
    turn_done_tab_id: Optional[int] = None,
) -> Dict[str, Any]:
    meta: Dict[str, Any] = {}
    if not lifecycle_options:
        return meta
    if lifecycle_options.get("ephemeral"):
        post_conv_id = _extract_conv_id(post_conv_url)
        if not ephemeral_started_fresh:
            return {"ephemeral_deleted": False, "ephemeral_error": "Skipped delete because turn did not start in a fresh chat."}
        if isinstance(target_tab_id, int) and target_tab_id > 0:
            if not isinstance(turn_done_tab_id, int) or turn_done_tab_id <= 0 or turn_done_tab_id != target_tab_id:
                return {"ephemeral_deleted": False, "ephemeral_error": "Skipped delete because turn tabId did not match pinned NEW_CHAT tab (missing or different)."}
        if not post_conv_id or (pre_turn_conv_id and post_conv_id == pre_turn_conv_id):
            return {"ephemeral_deleted": False, "ephemeral_error": "No new saved conversation ID to delete."}
        try:
            del_payload: Dict[str, Any] = {"type": "DELETE_CONVERSATION", "conversationId": post_conv_id}
            if isinstance(target_tab_id, int) and target_tab_id > 0:
                del_payload.update({"targetTabId": target_tab_id, "strictTargetTab": True})
            del_resp = await state.send_ext_request(ext, del_payload, timeout_s=15.0)
            resp_tab = del_resp.get("tabId")
            tab_mismatch = isinstance(target_tab_id, int) and target_tab_id > 0 and (not isinstance(resp_tab, int) or resp_tab != target_tab_id)
            deleted_ok = bool(del_resp.get("type") == "CONVERSATION_DELETED" and del_resp.get("ok") and not tab_mismatch)
            meta["ephemeral_deleted"] = deleted_ok
            if deleted_ok:
                state.session.reset()
                state.session.pending_handoff_brief = ""
                ext.url = str(del_resp.get("url") or "https://gemini.google.com/app")
                await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
            else:
                meta["ephemeral_error"] = str(del_resp.get("error") or "Delete conversation failed.")
        except Exception as exc:
            meta.update({"ephemeral_deleted": False, "ephemeral_error": str(exc)})
        return meta

    title_prefix = str(lifecycle_options.get("title_prefix") or "")
    if title_prefix:
        try:
            ren_payload: Dict[str, Any] = {"type": "RENAME_CONVERSATION", "prefix": title_prefix, "conversationId": _extract_conv_id(post_conv_url or ext.url)}
            if isinstance(target_tab_id, int) and target_tab_id > 0:
                ren_payload["targetTabId"] = target_tab_id
            ren_resp = await state.send_ext_request(ext, ren_payload, timeout_s=12.0)
            ok = bool(ren_resp.get("type") == "CONVERSATION_RENAMED" and ren_resp.get("ok"))
            meta.update({"title_prefix": title_prefix, "title_prefix_applied": ok})
            if ren_resp.get("title"):
                meta["conversation_title"] = str(ren_resp["title"])
            if not ok:
                meta["rename_error"] = str(ren_resp.get("error") or "Rename conversation failed.")
        except Exception as exc:
            meta.update({"title_prefix": title_prefix, "title_prefix_applied": False, "rename_error": str(exc)})
    return meta


def schedule_post_turn_usage_sync(state: Any, ext: ExtensionConnection) -> None:
    usage_cfg = state.config.get("usage") if isinstance(state.config.get("usage"), dict) else {}
    if not bool(usage_cfg.get("auto_sync_after_turn", usage_cfg.get("auto_sync_enabled", True))):
        return

    async def _runner() -> None:
        global _USAGE_SYNC_INFLIGHT
        if _USAGE_SYNC_INFLIGHT:
            return
        _USAGE_SYNC_INFLIGHT = True
        try:
            await asyncio.sleep(1.8)
            if ext.client_id not in state.extensions or state.turn_lock.locked():
                return
            resp = await state.send_ext_request(ext, {"type": "FETCH_OFFICIAL_USAGE"}, timeout_s=35.0)
            if resp and resp.get("type") == "OFFICIAL_USAGE":
                state.official_usage[ext.profile_id or state.active_profile_id()] = resp
                await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
        except Exception as exc:
            logger.debug("Post-turn official usage sync skipped: %s", exc)
        finally:
            _USAGE_SYNC_INFLIGHT = False

    try:
        asyncio.create_task(_runner())
    except RuntimeError:
        pass
