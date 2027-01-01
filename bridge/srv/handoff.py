"""Conversation preview extraction, context sync, and rolling compaction handoff."""

from __future__ import annotations

import asyncio
import logging
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from bridge.gemini_sse import estimate_tokens

from .config_helpers import _extract_conv_id
from .mcp_health import get_mcp_link_status
from .state import ExtensionConnection

logger = logging.getLogger("gemini_bridge")

_THINK_CANON = {"low": "low", "低": "low", "medium": "medium", "med": "medium", "中": "medium", "high": "high", "高": "high", "auto": "auto", "自动": "auto"}


def _canon_think(raw: Any) -> str:
    s = str(raw or "").strip().lower()
    return _THINK_CANON.get(s, s)


async def restore_new_chat_preferences(state: Any, ext: ExtensionConnection, *, fallback_think: str = "") -> None:
    """Re-apply preferred chat/task mode, model & thinking level after NEW_CHAT resets Gemini Web defaults."""
    cfg = state.config or {}
    desired_mode = str(cfg.get("gemini_mode") or "").strip().lower()
    if desired_mode in {"chat", "task"}:
        cur_mode = str(getattr(ext, "chat_mode", "") or "").strip().lower()
        if cur_mode != desired_mode:
            try:
                cm = await state.send_ext_request(ext, {"type": "SWITCH_CHAT_MODE", "target": desired_mode}, timeout_s=8.0)
                if isinstance(cm, dict) and cm.get("ok"):
                    ext.chat_mode = str(cm.get("chatMode") or desired_mode.title())
                    await asyncio.sleep(0.3)
            except Exception as exc:
                logger.debug("Post-new-chat SWITCH_CHAT_MODE skipped: %s", exc)

    actual_mode = str(getattr(ext, "chat_mode", "") or cfg.get("gemini_mode") or "chat").strip().lower()
    desired_model = str(cfg.get("preferred_model") or "").strip()
    switched_model = False
    if desired_model:
        cur_m = (ext.active_model or "").strip().lower()
        want_m = desired_model.lower()
        already_on_model = bool(cur_m and (want_m == cur_m or want_m in cur_m or cur_m in want_m))
        if not already_on_model:
            try:
                sm = await state.send_ext_request(ext, {"type": "SWITCH_MODEL", "target": desired_model}, timeout_s=8.0)
                if isinstance(sm, dict):
                    if sm.get("activeModel"):
                        ext.active_model = str(sm["activeModel"])
                    if "thinkingLevel" in sm:
                        ext.thinking_level = str(sm.get("thinkingLevel") or "")
                    switched_model = bool(sm.get("switched"))
            except Exception as exc:
                logger.debug("Post-new-chat SWITCH_MODEL skipped: %s", exc)
    if switched_model:
        await asyncio.sleep(0.35)

    desired_think = _canon_think(fallback_think or cfg.get("thinking_level"))
    if desired_think in {"low", "medium", "high", "auto"} and actual_mode != "task":
        need_switch = (
            switched_model
            or desired_think in {"high", "medium"}
            or _canon_think(ext.thinking_level) != desired_think
        )
        if need_switch:
            for attempt in range(2):
                try:
                    tr = await state.send_ext_request(ext, {"type": "SWITCH_THINKING", "target": desired_think}, timeout_s=8.0)
                    if isinstance(tr, dict):
                        if tr.get("activeModel"):
                            ext.active_model = str(tr["activeModel"])
                        if "thinkingLevel" in tr:
                            ext.thinking_level = str(tr.get("thinkingLevel") or "")
                        if tr.get("ok") and (_canon_think(ext.thinking_level) == desired_think or tr.get("switched")):
                            break
                except asyncio.TimeoutError:
                    logger.debug("Post-new-chat SWITCH_THINKING timed out on attempt %d; skipping retry.", attempt + 1)
                    break
                except Exception as exc:
                    logger.debug("Post-new-chat SWITCH_THINKING attempt %d skipped: %s", attempt + 1, exc)
                if attempt == 0:
                    await asyncio.sleep(0.7)


def _strip_project_memory_for_preview(text: str) -> str:
    s = str(text or "").strip()
    if s.startswith("[Project Memory loaded from"):
        parts = s.split("\n---\n", 1)
        if len(parts) == 2 and parts[1].strip():
            s = parts[1].strip()
    elif "\n---\n[Project Memory loaded from" in s:
        s = s.split("\n---\n[Project Memory loaded from", 1)[0].strip()
    return s


def _build_preview_from_messages(raw_messages: Any, limit: int = 4, max_chars: int = 100) -> List[Dict[str, str]]:
    if not isinstance(raw_messages, list) or not raw_messages:
        return []
    out: List[Dict[str, str]] = []
    for m in raw_messages[-max(1, limit):]:
        if not isinstance(m, dict):
            continue
        role = "user" if str(m.get("role") or "").lower() == "user" else "assistant"
        cleaned = _strip_project_memory_for_preview(str(m.get("text") or ""))
        raw_txt = re.sub(r"[*_`#]+", "", re.sub(r"\s+", " ", cleaned).strip()).strip()
        if not raw_txt:
            continue
        if len(raw_txt) > max_chars:
            raw_txt = raw_txt[: max_chars - 1].rstrip() + "…"
        out.append({"role": role, "text": raw_txt})
    return out


def _sync_session_from_extracted(state: Any, ext_tr: Dict[str, Any], ctx_stats: Optional[Dict[str, Any]] = None) -> None:
    msgs = ext_tr.get("messages") if isinstance(ext_tr.get("messages"), list) else []
    in_tok = out_tok = user_cnt = asst_cnt = 0
    for m in msgs:
        if not isinstance(m, dict):
            continue
        txt = str(m.get("text") or "").strip()
        if not txt:
            continue
        tok = estimate_tokens(txt)
        if str(m.get("role") or "").lower() == "user":
            user_cnt += 1
            in_tok += tok
        else:
            asst_cnt += 1
            out_tok += tok

    dom_stats = ctx_stats if isinstance(ctx_stats, dict) else (ext_tr.get("contextStats") if isinstance(ext_tr.get("contextStats"), dict) else {})
    turns = max(int(dom_stats.get("turns") or 0), user_cnt, asst_cnt)
    est_in = max(in_tok, int(dom_stats.get("estInTokens") or 0))
    est_out = max(out_tok, int(dom_stats.get("estOutTokens") or 0))
    if turns > 0 and (est_in + est_out) < turns * 900:
        est_in = max(est_in, turns * 300)
        est_out = max(est_out, turns * 650)
    conv_ref = str(ext_tr.get("url") or ext_tr.get("conversationId") or "").strip()
    if conv_ref and hasattr(state, "bind_session_conversation"):
        state.bind_session_conversation(conv_ref, profile_id=state.active_profile_id(), restore=True)
    elif conv_ref and hasattr(state, "restore_session_metrics_for_conv"):
        state.restore_session_metrics_for_conv(state.active_profile_id(), conv_ref)
    if turns > 0:
        state.session.turn_count = max(state.session.turn_count, turns)
        state.session.est_input_tokens = max(state.session.est_input_tokens, est_in)
        state.session.est_output_tokens = max(state.session.est_output_tokens, est_out)
        state.session.tool_card_count = max(state.session.tool_card_count, int(dom_stats.get("toolCards") or 0))


async def _fetch_conversation_preview(
    state: Any, ext: ExtensionConnection, limit: int = 4, ctx_stats: Optional[Dict[str, Any]] = None
) -> List[Dict[str, str]]:
    try:
        resp = await state.send_ext_request(ext, {"type": "EXTRACT_CONVERSATION"}, timeout_s=10.0)
        if isinstance(resp, dict) and resp.get("ok"):
            _sync_session_from_extracted(state, resp, ctx_stats=ctx_stats)
            return _build_preview_from_messages(resp.get("messages"), limit=limit)
    except Exception:
        pass
    return []


def _trim_single_verbatim(txt: str, max_msg_tokens: int = 4500) -> str:
    tok = estimate_tokens(txt)
    if tok <= max_msg_tokens or len(txt) < 1200:
        return txt
    keep_chars = max(800, int(len(txt) * (max_msg_tokens / max(1, tok))))
    head = keep_chars // 3
    tail = max(400, keep_chars - head)
    return txt[:head].rstrip() + "\n\n... [本条超长消息中段已省略，完整原文见本地归档] ...\n\n" + txt[-tail:].lstrip()


def _slice_recent_verbatim(
    messages: List[Dict[str, Any]], retain_budget_tokens: int
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], int]:
    if not messages or retain_budget_tokens <= 0:
        return list(messages), [], 0
    recent_rev: List[Dict[str, Any]] = []
    acc_tokens = 0
    split_idx = len(messages)
    for idx in range(len(messages) - 1, -1, -1):
        msg = messages[idx]
        txt = _trim_single_verbatim(str(msg.get("text") or "").strip())
        if not txt:
            split_idx = idx
            continue
        tok = estimate_tokens(txt)
        if acc_tokens + tok <= retain_budget_tokens:
            recent_rev.append({"role": msg.get("role", "user"), "text": txt})
            acc_tokens += tok
            split_idx = idx
        else:
            if not recent_rev:
                ratio = max(0.15, min(1.0, retain_budget_tokens / max(1, tok)))
                snippet = "... [前文已压缩]\n" + txt[-max(300, int(len(txt) * ratio)):]
                recent_rev.append({"role": msg.get("role", "user"), "text": snippet})
                acc_tokens = estimate_tokens(snippet)
                split_idx = idx
            break
    recent_rev.reverse()
    return messages[:split_idx], recent_rev, acc_tokens


async def perform_handoff(state: Any, ext: ExtensionConnection, execute_web_turn_fn: Any) -> Tuple[bool, str, str]:
    """Compress earlier history, preserve recent N% verbatim, archive/optionally delete old chat, open fresh chat."""
    cg = state.config.get("context_guard") or {}
    policy = state.get_context_guard_policy()
    t_per_card = int(cg.get("est_tokens_per_tool_card") or 2000)
    retain_pct = int(policy["retain_recent_pct"])
    archive_old = bool(policy["archive_old_chat"])
    delete_old = bool(policy["delete_old_chat_after_handoff"])

    extracted: Dict[str, Any] = {}
    try:
        extracted = await state.send_ext_request(ext, {"type": "EXTRACT_CONVERSATION"}, timeout_s=15.0)
    except Exception as exc:
        logger.warning("EXTRACT_CONVERSATION before handoff skipped: %s", exc)

    raw_messages = extracted.get("messages") if isinstance(extracted.get("messages"), list) else []
    old_url = str(extracted.get("url") or ext.url or "")
    old_conv_id = str(extracted.get("conversationId") or _extract_conv_id(old_url))
    old_title = str(extracted.get("title") or "").strip()

    dom_msg_tokens = sum(estimate_tokens(str(m.get("text") or "")) for m in raw_messages if isinstance(m, dict))
    prev_turns = state.session.turn_count
    prev_think = _canon_think(getattr(ext, "thinking_level", ""))
    prev_had_mcp = bool(
        state.session.tool_card_count > 0
        or get_mcp_link_status(state, probe_http=False).get("state") == "warm"
    )
    prev_total_tokens = max(state.session.total_est_tokens(t_per_card), dom_msg_tokens)
    retain_budget_tokens = (
        max(400, min(12000, int(round(prev_total_tokens * (retain_pct / 100.0)))))
        if retain_pct > 0 and prev_total_tokens > 0
        else 0
    )

    earlier_msgs, recent_msgs, recent_est_tokens = _slice_recent_verbatim(raw_messages, retain_budget_tokens)
    recent_verbatim_text = "\n\n".join(
        f"### [{'用户' if str(rm.get('role') or '').lower() == 'user' else '助手'}]\n{rm.get('text', '')}"
        for rm in recent_msgs
    ).strip()

    handoff_prompt = str(
        cg.get("handoff_prompt")
        or (
            "请将本会话中“较早的历史上下文”压缩为一份高保真交接摘要（控制在 1000 词以内，使用中文）："
            "1) 核心目标与硬性约束；2) 已完成的改动与已验证事实（保留精确文件路径、函数/类名、命令、端口与配置键）；"
            "3) 关键设计决策与踩过的坑；4) 当前未解决问题与待办事项。严禁调用任何工具。"
        )
    )
    if recent_msgs:
        handoff_prompt += (
            f"\n\n（系统说明：最近 {len(recent_msgs)} 条对话原文约占当前总上下文的 {retain_pct}% 将由系统原样保留并随交接包注入新会话，"
            "请重点浓缩这之前的较早历史，避免重复最近几条原文。）"
        )

    summary_parts: List[str] = []
    earlier_summary = ""
    if earlier_msgs or not recent_verbatim_text:
        async for ev in execute_web_turn_fn(ext, handoff_prompt, [], apply_prefix=False, new_chat=False, count_in_session=False):
            if ev["kind"] == "delta":
                summary_parts.append(ev["text"])
            elif ev["kind"] == "error":
                return False, f"Handoff summary failed: {ev['error']}", ""
            elif ev["kind"] == "done":
                earlier_summary = (ev.get("final_text") or "".join(summary_parts)).strip()

    if not earlier_summary and not recent_verbatim_text:
        return False, "Handoff summary returned empty text.", ""

    sections: List[str] = []
    if earlier_summary:
        sections.append(f"## 一、较早历史压缩摘要（前 {max(0, 100 - retain_pct)}% 上文）\n\n{earlier_summary}")
    if recent_verbatim_text:
        sections.append(f"## 二、最近原文留存（约占原上下文 {retain_pct}% · 共 {len(recent_msgs)} 条 / ~{recent_est_tokens:,} tok）\n\n{recent_verbatim_text}")
    combined_brief = "\n\n---\n\n".join(sections).strip()

    srv = sys.modules.get("bridge.server")
    handoffs_dir = Path(getattr(srv, "HANDOFFS_DIR", state._default_root / "handoffs")) if srv is not None else (state._default_root / "handoffs")
    handoffs_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    handoff_file = handoffs_dir / f"{stamp}.md"
    handoff_file.write_text(
        f"# Gemini Web Session Handoff ({stamp})\n\n"
        f"- Profile: `{state.active_profile_id()}`\n"
        f"- Previous conversation: `{old_title or old_conv_id or 'unknown'}` ({old_url or 'n/a'})\n"
        f"- Previous turns: {prev_turns}\n- Previous est tokens: ~{prev_total_tokens:,}\n"
        f"- Retention policy: recent {retain_pct}% verbatim (~{recent_est_tokens:,} tok, {len(recent_msgs)} msgs) + earlier compressed\n\n"
        f"---\n\n{combined_brief}\n",
        encoding="utf-8",
    )

    archive_path_str = ""
    if archive_old and raw_messages:
        safe_cid = re.sub(r"[^a-zA-Z0-9_-]", "", old_conv_id)[:24] or "chat"
        archive_file = handoffs_dir / f"archive_{stamp}_{safe_cid}.md"
        lines = [
            f"# Archived Gemini Web Conversation ({stamp})", "",
            f"- Profile: `{state.active_profile_id()}`", f"- Title: `{old_title or safe_cid}`",
            f"- URL: {old_url or 'n/a'}", f"- Turns: {prev_turns} | Est Tokens: ~{prev_total_tokens:,}",
            "", "---", "", "## Compressed Handoff Summary", "", earlier_summary or "(none)",
            "", "---", "", "## Full Original Transcript", "",
        ]
        for idx_m, m in enumerate(raw_messages, start=1):
            lines.append(f"### {idx_m}. [{'User' if str(m.get('role') or '').lower() == 'user' else 'Assistant'}]\n\n{m.get('text', '')}\n")
        archive_file.write_text("\n".join(lines), encoding="utf-8")
        archive_path_str = str(archive_file.resolve())

    new_url = "https://gemini.google.com/app"
    new_chat_ok = False
    new_chat_has_dom_state = False
    new_chat_err = ""
    for nc_attempt in range(2):
        try:
            opened = await state.send_ext_request(ext, {"type": "NEW_CHAT"}, timeout_s=30.0)
            if isinstance(opened, dict) and opened.get("type") == "NEW_CHAT_DONE" and opened.get("ok"):
                cand_url = str(opened.get("url") or "https://gemini.google.com/app")
                landed_cid = _extract_conv_id(cand_url)
                if landed_cid:
                    new_chat_err = f"NEW_CHAT stayed on existing conversation ({landed_cid})"
                else:
                    new_chat_ok = True
                    new_chat_has_dom_state = ("thinkingLevel" in opened or "activeModel" in opened or "chatMode" in opened)
                    new_url = cand_url
                    if opened.get("activeModel"):
                        ext.active_model = str(opened["activeModel"])
                    if "thinkingLevel" in opened:
                        ext.thinking_level = str(opened.get("thinkingLevel") or "")
                    if opened.get("chatMode"):
                        ext.chat_mode = str(opened["chatMode"])
                    break
            else:
                new_chat_err = str((opened or {}).get("error") or "NEW_CHAT did not confirm ready")
        except Exception as exc:
            new_chat_err = str(exc)
        if nc_attempt == 0:
            await asyncio.sleep(1.0)
    if not new_chat_ok:
        logger.warning("NEW_CHAT after handoff failed: %s", new_chat_err)
        return False, f"已保存交接包，但无法切换到全新空白对话 ({new_chat_err})。", str(handoff_file.resolve())

    old_deleted = False
    delete_error = ""
    if delete_old and old_conv_id and old_conv_id != _extract_conv_id(new_url):
        try:
            del_resp = await state.send_ext_request(ext, {"type": "DELETE_CONVERSATION", "conversationId": old_conv_id}, timeout_s=15.0)
            old_deleted = bool(del_resp.get("type") == "CONVERSATION_DELETED" and del_resp.get("ok"))
            if not old_deleted:
                delete_error = str(del_resp.get("error") or "Delete conversation returned false")
        except Exception as exc:
            delete_error = str(exc)
    await asyncio.sleep(0.5)
    if new_chat_has_dom_state:
        await restore_new_chat_preferences(state, ext, fallback_think=prev_think)

    state.reset_conversation_state(reason="handoff_new_chat")
    ext.url = new_url
    state.session.pending_handoff_brief = combined_brief
    state.session.last_handoff_path = str(handoff_file.resolve())
    state.session.last_handoff_meta = {
        "stamp": stamp, "prev_turns": prev_turns, "prev_est_tokens": prev_total_tokens,
        "retain_recent_pct": retain_pct, "retained_messages": len(recent_msgs),
        "retained_est_tokens": recent_est_tokens, "archive_path": archive_path_str,
        "old_conv_id": old_conv_id, "old_chat_deleted": old_deleted, "delete_error": delete_error,
        "prev_had_mcp": prev_had_mcp,
    }
    state.save_pending_handoff()
    await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
    return True, combined_brief, str(handoff_file.resolve())
