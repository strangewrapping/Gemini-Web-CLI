"""Interactive web turn streaming orchestrator."""

from __future__ import annotations

import asyncio
import functools
import inspect
import logging
import sys
from pathlib import Path
from typing import Any, AsyncGenerator, Dict, List, Optional, Set, Tuple

from bridge.constants import DEFAULT_HARD_WARN_TOKENS
from bridge.gemini_sse import build_gemini_chunk, estimate_tokens, extract_latest_user_turn, parse_slash_directive

from .auto_vision import (
    AUTO_VISION_PROMPT_MARKER,
    AUTO_VISION_PROTOCOL_PROMPT,
    build_vision_followup_prompt,
    extract_view_image_requests,
    get_auto_vision_policy,
    resolve_and_load_vision_images,
    should_inject_vision_protocol,
)
from .config_helpers import _extract_conv_id
from .formatters import context_guard_footer
from .handoff import _build_preview_from_messages, perform_handoff, restore_new_chat_preferences
from .mcp_health import (
    evaluate_mcp_preflight,
    get_mcp_link_status,
    is_mcp_auth_error_reply,
    is_mcp_disconnect_reply,
    is_mcp_enabled,
    mark_mcp_auth_expired,
    mark_mcp_disconnected,
    mark_mcp_warm,
)
from .slash_handlers import handle_handoff_config_subcmd, handle_prelock_slash
from .stream_guarded import stream_guarded_turn
from .turn_engine import _resolve_prefix_decision, _should_apply_prefix, apply_post_turn_lifecycle, execute_web_turn as _raw_exec_turn, schedule_post_turn_usage_sync
from .ws_sync import wait_dom_sync_idle

logger = logging.getLogger("gemini_bridge")


def _resolve_post_handoff_prefix(state: Any, cur_apply: bool, cur_reason: str, *, explicit_mcp: bool = False) -> tuple[bool, str]:
    """Re-evaluate MCP prefix on a fresh handed-off chat; strict manual mode never silently mounts."""
    if not is_mcp_enabled(state):
        return False, ""
    if explicit_mcp:
        return True, cur_reason
    mode = str((state.resolve_prefix_settings() or {}).get("mode") or "smart").strip().lower()
    if mode == "manual":
        return False, ""
    apply_p, reason = _resolve_prefix_decision(state, None)
    if apply_p:
        return True, reason or cur_reason
    perm = str((state.config or {}).get("permission_mode") or "ask").lower()
    prev_had = bool((state.session.last_handoff_meta or {}).get("prev_had_mcp"))
    if prev_had and perm != "readonly":
        st = get_mcp_link_status(state, probe_http=False).get("state")
        if st not in {"offline", "auth_expired", "web_missing", "disabled"}:
            return True, "handoff_reattach"
    return cur_apply, cur_reason


def _get_exec_turn(state: Any):
    srv = sys.modules.get("bridge.server")
    fn = getattr(srv, "execute_web_turn", None) if srv is not None else None
    return fn if callable(fn) else functools.partial(_raw_exec_turn, state)


def _supports_kwarg(fn: Any, name: str) -> bool:
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    for p in sig.parameters.values():
        if p.kind == inspect.Parameter.VAR_KEYWORD or p.name == name:
            return True
    return False


async def stream_turn_chunks(
    state: Any,
    body: Dict[str, Any],
    model_alias: str,
    *,
    guarded_options: Optional[Dict[str, Any]] = None,
    lifecycle_options: Optional[Dict[str, Any]] = None,
    cli_cwd: str = "",
) -> AsyncGenerator[Dict[str, Any], None]:
    """Core turn processor yielding Gemini GenerateContentResponse chunks."""
    is_guarded = bool(guarded_options and guarded_options.get("guarded", True))
    allow_local_att = True if not is_guarded else bool(guarded_options.get("allow_local_attachments", False))
    parsed = extract_latest_user_turn(body, allow_local_attachments=allow_local_att, unwrap_agy_envelope=(not is_guarded))

    if guarded_options is not None:
        async for ch in stream_guarded_turn(state, parsed, model_alias, guarded_options, lifecycle_options):
            yield ch
        return

    if parsed.is_agy_aux_request or "flash-lite" in model_alias.lower():
        title_snippet = (parsed.text or "Gemini Web Session").strip().splitlines()[0][:40]
        yield build_gemini_chunk(
            title_snippet or "Gemini Web Session", finish_reason="STOP",
            usage_metadata={"promptTokenCount": 8, "candidatesTokenCount": 4, "totalTokenCount": 12}, model_version=model_alias,
        )
        return

    if parsed.image_errors:
        err_msg = "\n".join(f"- {e}" for e in parsed.image_errors)
        ch = build_gemini_chunk("**Media attachment error:**\n" + err_msg, finish_reason="STOP", model_version=model_alias)
        ch["bridgeError"] = {"code": "media_error", "error": err_msg}
        yield ch
        return

    directive = parse_slash_directive(parsed.text)
    prelock_gen = await handle_prelock_slash(state, directive, parsed.text, model_alias)
    if prelock_gen is not None:
        async for ch in prelock_gen:
            yield ch
        return

    if directive.command not in {"new", "handoff"}:
        pf = evaluate_mcp_preflight(
            state,
            cli_cwd=cli_cwd,
            explicit_mcp=(directive.command == "mcp"),
            directive_cmd=directive.command,
        )
        if pf.get("action") == "block":
            b_msg = str(pf.get("message") or "MCP preflight blocked.")
            b_code = str(pf.get("code") or "mcp_blocked")
            ch = build_gemini_chunk(b_msg, finish_reason="STOP", model_version=model_alias)
            ch["bridgeError"] = {"code": b_code, "error": b_msg}
            yield ch
            return

    if getattr(state, "stop_in_progress", False):
        stop_wait_end = asyncio.get_running_loop().time() + 8.0
        while getattr(state, "stop_in_progress", False) and asyncio.get_running_loop().time() < stop_wait_end:
            await asyncio.sleep(0.1)

    if state.get_active_extension() is None:
        yield build_gemini_chunk("**Gemini Web Bridge is not connected to Chrome extension.**", finish_reason="STOP", model_version=model_alias)
        return
    if state.turn_lock.locked():
        yield build_gemini_chunk("**Gemini Web tab is busy generating another response.** Please wait a moment and try again.", finish_reason="STOP", model_version=model_alias)
        return

    exec_turn = _get_exec_turn(state)
    async with state.turn_lock:
        ext = state.get_active_extension()
        if ext is None:
            yield build_gemini_chunk("**Gemini Web Bridge is not connected.** The selected profile is offline.", finish_reason="STOP", model_version=model_alias)
            return

        ephemeral_req = bool((lifecycle_options or {}).get("ephemeral"))
        ephemeral_started_fresh = False
        pre_turn_conv_id = _extract_conv_id(ext.url)
        pinned_tab_id: Optional[int] = None
        auto_wake_reason = ""

        if directive.command == "new":
            try:
                opened = await state.send_ext_request(ext, {"type": "NEW_CHAT"}, timeout_s=45.0)
                if opened.get("type") != "NEW_CHAT_DONE" or not opened.get("ok"):
                    yield build_gemini_chunk(f"Failed to open new chat: {str(opened.get('error') or 'unknown')[:200]}", finish_reason="STOP", model_version=model_alias)
                    return
            except Exception as exc:
                yield build_gemini_chunk(f"Failed to open new chat: `{exc}`", finish_reason="STOP", model_version=model_alias)
                return
            state.reset_conversation_state(reason="new_conversation", clear_handoff=True)
            ephemeral_started_fresh = True
            if isinstance(opened.get("tabId"), int) and opened.get("tabId") > 0:
                pinned_tab_id = int(opened["tabId"])
            if opened.get("url"):
                ext.url = str(opened["url"])
            if opened.get("chatMode"):
                ext.chat_mode = str(opened["chatMode"])
            if "thinkingLevel" in opened or "activeModel" in opened or "chatMode" in opened:
                await restore_new_chat_preferences(state, ext)
            await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
            if not directive.arg and not parsed.images:
                yield build_gemini_chunk("Opened a fresh Gemini Web chat and reset session counters to 0.", finish_reason="STOP", model_version=model_alias)
                return
            prompt_to_send, apply_prefix = directive.arg, _should_apply_prefix(state, None)
        elif directive.command == "handoff":
            cfg_chunk = await handle_handoff_config_subcmd(state, directive.arg.strip(), model_alias)
            if cfg_chunk is not None:
                yield cfg_chunk
                return
            pol = state.get_context_guard_policy()
            yield build_gemini_chunk(f"> [滚存交接：保留最近 {pol['retain_recent_pct']}% 原文 + 压缩更早上文，正在交接到新会话...]\n\n", model_version=model_alias)
            ok, summary_or_err, handoff_path = await perform_handoff(state, ext, exec_turn)
            if not ok:
                yield build_gemini_chunk(f"**Handoff failed:** {summary_or_err}", finish_reason="STOP", model_version=model_alias)
                return
            meta = state.session.last_handoff_meta or {}
            file_link = f"file:///{Path(handoff_path).as_posix()}"
            archive_line = f"\n- 完整旧会话本地归档: [{Path(str(meta['archive_path'])).name}](file:///{Path(str(meta['archive_path'])).as_posix()})" if meta.get("archive_path") else ""
            del_line = ("\n- 网页端旧会话: " + ("已自动删除" if meta.get("old_chat_deleted") else f"删除跳过 ({meta.get('delete_error') or '无旧会话ID'})")) if pol["delete_old_chat_after_handoff"] else ""
            if not directive.arg and not parsed.images:
                msg = (
                    f"### 会话滚存交接完成\n- 交接简报: [{Path(handoff_path).name}]({file_link}){archive_line}{del_line}\n"
                    f"- 留存结构: 最近 `{meta.get('retain_recent_pct', pol['retain_recent_pct'])}%` 原文（{meta.get('retained_messages', 0)} 条 / ~{meta.get('retained_est_tokens', 0):,} tok）+ 更早历史压缩摘要\n"
                    f"- 已切换到全新空白对话；直接输入下一句即自动带入该交接包开始。\n\n---\n{summary_or_err}"
                )
                yield build_gemini_chunk(msg, finish_reason="STOP", model_version=model_alias)
                return
            yield build_gemini_chunk(f"> [交接包已保存 [{Path(handoff_path).name}]({file_link})，直接在新会话继续执行...]\n\n", model_version=model_alias)
            brief = state.session.pending_handoff_brief
            state.clear_pending_handoff()
            prompt_to_send = f"[Session Handoff Brief]\n{brief}\n\n[User Request]\n{directive.arg}"
            apply_prefix, auto_wake_reason = _resolve_post_handoff_prefix(state, False, "")
        else:
            if directive.command == "raw":
                prompt_to_send, apply_prefix = directive.arg, False
            elif directive.command == "web":
                prompt_to_send = f"Use native Google Search to find accurate, up-to-date information and include clickable Markdown citation links for your sources.\n\n{directive.arg}"
                apply_prefix = False
            elif directive.command == "mcp":
                prompt_to_send, apply_prefix = directive.arg, True
            else:
                prompt_to_send = parsed.text
                apply_prefix, auto_wake_reason = _resolve_prefix_decision(state, None)

            if ephemeral_req:
                try:
                    opened = await state.send_ext_request(ext, {"type": "NEW_CHAT"}, timeout_s=45.0)
                    if opened.get("type") != "NEW_CHAT_DONE" or not opened.get("ok"):
                        yield build_gemini_chunk(f"**Gemini Web Error (`ephemeral_new_chat_failed`):** {str(opened.get('error') or '')[:200]}", finish_reason="STOP", model_version=model_alias)
                        return
                except Exception as exc:
                    yield build_gemini_chunk(f"**Gemini Web Error (`ephemeral_new_chat_failed`):** `{exc}`", finish_reason="STOP", model_version=model_alias)
                    return
                state.session.reset()
                state.session.pending_handoff_brief = ""
                ephemeral_started_fresh = True
                if isinstance(opened.get("tabId"), int) and opened.get("tabId") > 0:
                    pinned_tab_id = int(opened["tabId"])
                if opened.get("url"):
                    ext.url = str(opened["url"])
                await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})

            cg = state.config.get("context_guard") or {}
            policy = state.get_context_guard_policy()
            t_per_card = int(cg.get("est_tokens_per_tool_card") or 2000)
            hard_tok = int(cg.get("hard_warn_tokens") or DEFAULT_HARD_WARN_TOKENS)
            thr_pct = int(policy["auto_handoff_threshold_pct"])
            ctx_pct_now = (state.session.total_est_tokens(t_per_card, include_live=False) / max(1, hard_tok)) * 100.0
            if (
                not ephemeral_req
                and policy["auto_handoff"]
                and ctx_pct_now >= thr_pct
                and (state.session.turn_count >= 2 or ctx_pct_now >= 95.0)
            ):
                yield build_gemini_chunk(
                    f"> [自动滚存交接：当前上下文已达 {int(round(ctx_pct_now))}%（阈值 {thr_pct}% / {state.session.turn_count} 轮）— 保留最近 {policy['retain_recent_pct']}% 原文、压缩更早上文并交接到新会话...]\n\n",
                    model_version=model_alias,
                )
                ok, _, h_path = await perform_handoff(state, ext, exec_turn)
                if ok:
                    yield build_gemini_chunk(f"> [自动交接完成：已保存 [{Path(h_path).name}](file:///{Path(h_path).as_posix()})，正在新会话直接继续你的请求...]\n\n", model_version=model_alias)
                else:
                    yield build_gemini_chunk("> [自动滚存交接失败，已跳过并在当前会话继续。]\n\n", model_version=model_alias)

            context_blocks: List[str] = []
            need_history = bool(parsed.history_text and (state.session.turn_count == 0 or parsed.history_turns > state.session.turn_count * 2 + 1))
            if parsed.system_text and (state.session.turn_count == 0 or need_history):
                context_blocks.append(f"[System Context]\n{parsed.system_text}")
            if need_history:
                context_blocks.append(f"[Previous Conversation Context]\n{parsed.history_text}")
            if context_blocks:
                prompt_to_send = "\n\n".join(context_blocks) + f"\n\n[Current User Request]\n{prompt_to_send}"
            if state.session.pending_handoff_brief and not ephemeral_req:
                brief = state.session.pending_handoff_brief
                state.clear_pending_handoff()
                prompt_to_send = f"[Session Handoff Brief]\n{brief}\n\n[User Request]\n{prompt_to_send}"
                if directive.command not in {"raw", "web"}:
                    apply_prefix, auto_wake_reason = _resolve_post_handoff_prefix(
                        state, apply_prefix, auto_wake_reason, explicit_mcp=(directive.command == "mcp")
                    )

        await wait_dom_sync_idle(state, timeout_s=3.5)
        if auto_wake_reason:
            yield {"bridgeEvent": {"type": "TURN_STAGE", "stage": "mcp_auto_wake", "detail": auto_wake_reason}}
        init_in_tok = estimate_tokens(prompt_to_send) + len(parsed.images) * 1024
        usage_meta = {"promptTokenCount": init_in_tok, "candidatesTokenCount": 0, "totalTokenCount": init_in_tok}
        mcp_cfg_now = state.resolve_prefix_settings() or {}
        mcp_mode_now = str(mcp_cfg_now.get("mode") or "smart").strip().lower()
        mcp_on_now = is_mcp_enabled(state)
        perm_now = str((state.config or {}).get("permission_mode") or "ask").lower()
        retry_cfg_ok = bool(mcp_cfg_now.get("auto_retry_on_disconnect", True))
        # Strict manual mode: NEVER silently retry/mount MCP on non-/mcp turns,
        # but DO protect an explicit `/mcp <prompt>` turn from mid-turn disconnect!
        allow_auto_retry = bool(
            mcp_on_now
            and retry_cfg_ok
            and directive.command not in {"raw", "web"}
            and perm_now != "readonly"
            and (directive.command == "mcp" if mcp_mode_now == "manual" else True)
        )
        vision_policy = get_auto_vision_policy(state)
        vision_enabled = bool(
            vision_policy["enabled"]
            and directive.command not in {"raw", "web"}
            and perm_now != "readonly"
        )
        injected_vision_protocol = False
        if (
            not ephemeral_req
            and should_inject_vision_protocol(
                state,
                directive_cmd=directive.command,
                is_mcp_on=mcp_on_now,
                perm_mode=perm_now,
            )
            and AUTO_VISION_PROMPT_MARKER not in prompt_to_send
        ):
            prompt_to_send = f"{AUTO_VISION_PROTOCOL_PROMPT}\n\n{prompt_to_send}"
            injected_vision_protocol = True

        supports_vision_kw = _supports_kwarg(exec_turn, "auto_vision_enabled")
        cur_prompt = prompt_to_send
        cur_images = list(parsed.images)
        cur_apply_prefix = apply_prefix
        mcp_retry_used = False
        vision_hop = 0
        vision_error_only_hops = 0
        seen_vision_fps: Set[Tuple[str, int, int]] = set()
        total_in_t = 0
        total_out_t = 0
        total_ctx_tools = 0
        max_loop_iters = max(4, int(vision_policy["max_hops"]) + 3)

        for _loop_idx in range(max_loop_iters):
            continuing = False
            chip_fell_back = False
            exec_kwargs: Dict[str, Any] = {
                "apply_prefix": cur_apply_prefix,
                "new_chat": False,
                "model_alias": model_alias,
                "target_tab_id": pinned_tab_id,
                "strict_target_tab": bool(ephemeral_req and pinned_tab_id),
            }
            if supports_vision_kw:
                exec_kwargs["auto_vision_enabled"] = vision_enabled
                exec_kwargs["auto_vision_interrupt"] = bool(vision_policy["auto_interrupt"])
                exec_kwargs["auto_vision_collect_window_s"] = float(vision_policy["collect_window_s"])

            async for ev in exec_turn(ext, cur_prompt, cur_images, **exec_kwargs):
                if ev["kind"] in {"tool_event", "bridge_notice", "media_output", "file_output"}:
                    if ev["kind"] == "bridge_notice" and isinstance(ev.get("event"), dict) and ev["event"].get("stage") == "chip_fallback":
                        chip_fell_back = True
                    yield {"bridgeEvent": ev["event"]}
                elif ev["kind"] == "thought":
                    yield build_gemini_chunk(ev["text"], thought=True, model_version=model_alias)
                elif ev["kind"] == "delta":
                    yield build_gemini_chunk(ev["text"], model_version=model_alias)
                elif ev["kind"] == "error":
                    code = ev.get("code", "error")
                    hint = "\n\n> Your last prompt was cached. Run `/handoff` or `/new` to open a fresh chat." if code == "context_limit" else ""
                    err_chunk = build_gemini_chunk(f"\n\n**Gemini Web Error (`{code}`):** {ev.get('error')}{hint}", finish_reason="STOP", usage_metadata=usage_meta, model_version=model_alias)
                    err_chunk["bridgeError"] = {"code": str(code), "error": str(ev.get("error") or "")}
                    yield err_chunk
                    return
                elif ev["kind"] == "done":
                    final_txt = str(ev.get("final_text") or "")
                    tool_cards = int(ev.get("tool_cards") or 0)
                    in_t, out_t = int(ev.get("in_tokens") or 0), int(ev.get("out_tokens") or 0)
                    ctx_tools = int(ev.get("context_tool_units") if ev.get("context_tool_units") is not None else (ev.get("tool_cards") or 0))
                    total_in_t += in_t
                    total_out_t += out_t
                    total_ctx_tools += ctx_tools
                    if injected_vision_protocol and hasattr(state.session, "vision_protocol_injected"):
                        state.session.vision_protocol_injected = True

                    disconnected = is_mcp_disconnect_reply(final_txt, tool_cards)
                    if disconnected:
                        mcp_now = get_mcp_link_status(state, probe_http=True)
                        if is_mcp_auth_error_reply(final_txt, tool_cards) or mcp_now.get("state") == "auth_expired":
                            mark_mcp_auth_expired(state)
                            yield {"bridgeEvent": {"type": "TURN_STAGE", "stage": "mcp_auth_expired", "detail": "oauth_401"}}
                        else:
                            mark_mcp_disconnected(state, reason="reply_disconnected")
                            if (not mcp_retry_used) and allow_auto_retry and mcp_now.get("state") not in {"offline", "auth_expired", "web_missing", "disabled"}:
                                mcp_retry_used = True
                                yield {"bridgeEvent": {"type": "TURN_STAGE", "stage": "mcp_auto_retry", "detail": "reply_disconnected"}}
                                await asyncio.sleep(0.6)
                                cur_apply_prefix = True
                                continuing = True
                                break
                    elif tool_cards > 0 or (cur_apply_prefix and not chip_fell_back):
                        mark_mcp_warm(state, conv_id=str(ev.get("conversation_url") or ext.url or ""))

                    if not disconnected and vision_enabled:
                        vision_reqs = list(ev.get("vision_requests") or []) or extract_view_image_requests(final_txt)
                        if vision_reqs:
                            max_hops = int(vision_policy["max_hops"])
                            if vision_hop >= max_hops:
                                yield {
                                    "bridgeEvent": {
                                        "type": "AUTO_VISION",
                                        "status": "hop_limit",
                                        "hop": vision_hop,
                                        "max_hops": max_hops,
                                        "requested": vision_reqs,
                                    }
                                }
                            else:
                                vres = resolve_and_load_vision_images(
                                    vision_reqs,
                                    state=state,
                                    cli_cwd=cli_cwd,
                                    seen_fingerprints=seen_vision_fps,
                                )
                                if not vres.images and not vres.errors:
                                    yield {
                                        "bridgeEvent": {
                                            "type": "AUTO_VISION",
                                            "status": "all_duplicates",
                                            "hop": vision_hop,
                                            "max_hops": max_hops,
                                            "skipped": vres.skipped_duplicates,
                                        }
                                    }
                                elif not vres.images and vres.errors and vision_error_only_hops >= 1:
                                    yield {
                                        "bridgeEvent": {
                                            "type": "AUTO_VISION",
                                            "status": "error_limit",
                                            "hop": vision_hop,
                                            "max_hops": max_hops,
                                            "errors": vres.errors,
                                        }
                                    }
                                else:
                                    if vres.images:
                                        vision_error_only_hops = 0
                                    else:
                                        vision_error_only_hops += 1
                                    vision_hop += 1
                                    was_interrupted = bool(ev.get("vision_interrupted"))
                                    yield {
                                        "bridgeEvent": {
                                            "type": "AUTO_VISION",
                                            "status": "continuing",
                                            "hop": vision_hop,
                                            "max_hops": max_hops,
                                            "interrupted": was_interrupted,
                                            "attached": vres.attached_labels,
                                            "skipped": vres.skipped_duplicates,
                                            "errors": vres.errors,
                                        }
                                    }
                                    cur_prompt = build_vision_followup_prompt(vres, hop=vision_hop, max_hops=max_hops)
                                    cur_images = vres.images
                                    cur_apply_prefix = _resolve_prefix_decision(state, None)[0]
                                    await asyncio.sleep(0.45 if was_interrupted else 0.2)
                                    continuing = True
                                    break

                    cg_u = state.config.get("context_guard") or {}
                    t_per_u = int(cg_u.get("est_tokens_per_tool_card") or 2000)
                    tool_tok = total_ctx_tools * t_per_u
                    usage_meta = {
                        "promptTokenCount": total_in_t,
                        "candidatesTokenCount": total_out_t,
                        "toolCardCount": total_ctx_tools,
                        "toolTokens": tool_tok,
                        "totalTokenCount": total_in_t + total_out_t + tool_tok,
                    }
                    await apply_post_turn_lifecycle(
                        state, ext, lifecycle_options=lifecycle_options, ephemeral_started_fresh=ephemeral_started_fresh,
                        pre_turn_conv_id=pre_turn_conv_id, post_conv_url=str(ev.get("turn_done_url") or ""),
                        target_tab_id=pinned_tab_id, turn_done_tab_id=ev.get("turn_done_tab_id"),
                    )
                    if not ephemeral_req:
                        pid_now = ext.profile_id or state.active_profile_id()
                        conv_url_now = str(ev.get("conversation_url") or ext.url or "")
                        prev_entry = state.get_last_session(pid_now) or {}
                        prev_list = list(prev_entry.get("preview") or []) if prev_entry.get("conv_id") == _extract_conv_id(conv_url_now) else []
                        u_snip = _build_preview_from_messages([{"role": "user", "text": parsed.text}], limit=1)
                        a_snip = _build_preview_from_messages([{"role": "assistant", "text": final_txt}], limit=1)
                        cg_now = state.config.get("context_guard") or {}
                        t_card_now = int(cg_now.get("est_tokens_per_tool_card") or 2000)
                        hard_tok_now = max(1, int(cg_now.get("hard_warn_tokens") or DEFAULT_HARD_WARN_TOKENS))
                        pct_now = min(100, int(round(state.session.total_est_tokens(t_card_now) / hard_tok_now * 100)))
                        state.record_last_session(
                            pid_now, conv_url_now, turns=state.session.turn_count,
                            ctx_pct=1 if (state.session.turn_count > 0 and pct_now == 0) else pct_now,
                            preview=(prev_list + u_snip + a_snip)[-4:],
                            est_in=state.session.est_input_tokens,
                            est_out=state.session.est_output_tokens,
                            tool_cards=state.session.tool_card_count,
                            workspace_root=cli_cwd or None,
                        )
                        schedule_post_turn_usage_sync(state, ext)
                    yield build_gemini_chunk(context_guard_footer(state), finish_reason="STOP", usage_metadata=usage_meta, model_version=model_alias)
                    return
            if not continuing:
                return
