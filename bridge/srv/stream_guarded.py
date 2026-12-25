"""Guarded MCP turn streaming orchestrator (U8.1a / U8.3 contract)."""

from __future__ import annotations

import functools
import sys
from typing import Any, AsyncGenerator, Dict, Optional

from bridge.gemini_sse import build_gemini_chunk

from .config_helpers import _extract_conv_id, _map_bridge_error_code
from .turn_engine import _should_apply_prefix, apply_post_turn_lifecycle, execute_web_turn as _raw_exec_turn


def _get_exec_turn(state: Any):
    srv = sys.modules.get("bridge.server")
    fn = getattr(srv, "execute_web_turn", None) if srv is not None else None
    return fn if callable(fn) else functools.partial(_raw_exec_turn, state)


async def stream_guarded_turn(
    state: Any,
    parsed: Any,
    model_alias: str,
    guarded_options: Dict[str, Any],
    lifecycle_options: Optional[Dict[str, Any]],
) -> AsyncGenerator[Dict[str, Any], None]:
    req_id = str(guarded_options.get("request_id") or "")
    allow_local_att = bool(guarded_options.get("allow_local_attachments", False))
    if not allow_local_att and parsed.images:
        yield {"guarded_error": {"error_code": "invalid_args", "dispatch_outcome": "preflight_rejected", "request_id": req_id, "error": "Attachments are not allowed on text-only guarded MCP turns."}}
        return
    if state.turn_lock.locked():
        yield {"guarded_error": {"error_code": "busy", "dispatch_outcome": "preflight_rejected", "request_id": req_id, "error": "Gemini Web tab is busy generating another response."}}
        return
    async with state.turn_lock:
        ext = state.get_active_extension()
        if ext is None:
            yield {"guarded_error": {"error_code": "offline", "dispatch_outcome": "preflight_rejected", "request_id": req_id, "error": "Gemini Web Bridge extension is not connected."}}
            return
        expected_profile = str(guarded_options.get("expected_profile") or "")
        if expected_profile and ext.profile_id != expected_profile:
            yield {"guarded_error": {"error_code": "offline", "dispatch_outcome": "preflight_rejected", "request_id": req_id, "error": f"Active bridge profile '{ext.profile_id}' does not match expected '{expected_profile}'."}}
            return
        if isinstance(ext.capabilities, dict) and ext.capabilities and not ext.capabilities.get("guarded_mcp_turn"):
            yield {"guarded_error": {"error_code": "mode_mismatch", "dispatch_outcome": "preflight_rejected", "request_id": req_id, "error": "Connected extension does not advertise guarded_mcp_turn capability."}}
            return

        req_existing_tab = bool(guarded_options.get("require_existing_tab", True))
        ephemeral_req = bool((lifecycle_options or {}).get("ephemeral"))
        ephemeral_started_fresh = False
        pre_turn_conv_id = _extract_conv_id(ext.url)
        pinned_tab_id: Optional[int] = None
        if guarded_options.get("new_chat") or ephemeral_req:
            try:
                new_payload: Dict[str, Any] = {"type": "NEW_CHAT"}
                if req_existing_tab:
                    new_payload["requireExistingTab"] = True
                opened = await state.send_ext_request(ext, new_payload, timeout_s=30.0)
                if opened.get("type") != "NEW_CHAT_DONE" or not opened.get("ok"):
                    err_code = _map_bridge_error_code(str(opened.get("code") or ""), str(opened.get("error") or ""))
                    yield {"guarded_error": {"error_code": err_code, "dispatch_outcome": "preflight_rejected", "request_id": req_id, "error": str(opened.get("error") or "Could not reset Gemini Web conversation.")[:240]}}
                    return
            except Exception as exc:
                yield {"guarded_error": {"error_code": "offline", "dispatch_outcome": "preflight_rejected", "request_id": req_id, "error": f"Failed to reset Gemini Web conversation: {exc}"}}
                return
            state.session.reset()
            state.session.pending_handoff_brief = ""
            ephemeral_started_fresh = True
            if isinstance(opened.get("tabId"), int) and opened.get("tabId") > 0:
                pinned_tab_id = int(opened["tabId"])
            if opened.get("url"):
                ext.url = str(opened["url"])
            await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})

        prefix_mode = str(guarded_options.get("mcp_prefix") or "auto")
        apply_prefix = True if prefix_mode == "on" else (False if prefix_mode == "off" else _should_apply_prefix(state, None))
        images_to_send = list(parsed.images) + list(guarded_options.get("inline_images") or [])
        exec_turn = _get_exec_turn(state)
        async for ev in exec_turn(
            ext,
            parsed.text,
            images_to_send,
            apply_prefix=apply_prefix,
            new_chat=False,
            model_alias=model_alias,
            require_existing_tab=req_existing_tab,
            guarded_mcp=bool(guarded_options.get("guarded", True)),
            disallow_attachments=(not allow_local_att),
            preferred_mode_override=str(guarded_options.get("preferred_mode") or "") or None,
            request_id=req_id,
            target_tab_id=pinned_tab_id,
            strict_target_tab=bool(ephemeral_req and pinned_tab_id),
        ):
            if ev["kind"] == "thought":
                yield build_gemini_chunk(ev["text"], thought=True, model_version=model_alias)
            elif ev["kind"] == "delta":
                yield build_gemini_chunk(ev["text"], model_version=model_alias)
            elif ev["kind"] == "error":
                raw_code = str(ev.get("code") or "turn_error")
                err_text = str(ev.get("error") or "Gemini Web turn failed")
                mapped_code = _map_bridge_error_code(raw_code, err_text)
                phase = str(ev.get("dispatch_phase") or "")
                outcome = phase if phase in {"preflight_rejected", "failed_after_submit", "submission_uncertain"} else (
                    "submission_uncertain" if raw_code in {"timeout", "ws_disconnected"} else (
                        "preflight_rejected" if mapped_code in {"no_tab", "offline", "busy", "composer_dirty"} else "failed_after_submit"
                    )
                )
                yield {"guarded_error": {"error_code": mapped_code, "dispatch_outcome": outcome, "request_id": req_id, "error": err_text}}
                return
            elif ev["kind"] == "done":
                in_t, out_t = int(ev.get("in_tokens") or 0), int(ev.get("out_tokens") or 0)
                usage_meta = {"promptTokenCount": in_t, "candidatesTokenCount": out_t, "totalTokenCount": in_t + out_t}
                chips = int(ev.get("source_chips_count") or 0)
                chunk_done = build_gemini_chunk("", finish_reason="STOP", usage_metadata=usage_meta, model_version=model_alias)
                chunk_done["guarded_meta"] = {
                    "request_id": req_id, "source_chips_count": chips, "citations_observed": chips > 0,
                    "conversation_url": str(ev.get("conversation_url") or ""), "mcp_prefix_applied": apply_prefix,
                    "saved_images": list(ev.get("saved_images") or []),
                }
                lc_meta = await apply_post_turn_lifecycle(
                    state, ext, lifecycle_options=lifecycle_options, ephemeral_started_fresh=ephemeral_started_fresh,
                    pre_turn_conv_id=pre_turn_conv_id, post_conv_url=str(ev.get("turn_done_url") or ""),
                    target_tab_id=pinned_tab_id, turn_done_tab_id=ev.get("turn_done_tab_id"),
                )
                if lc_meta:
                    chunk_done["guarded_meta"].update(lc_meta)
                yield chunk_done
                return
