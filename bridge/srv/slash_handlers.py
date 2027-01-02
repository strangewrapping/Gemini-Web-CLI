"""Server-side slash directive handlers (/status, /context, /usage, /model, /think, /mode, /history, /handoff config)."""

from __future__ import annotations

import logging
import re
import time
from typing import Any, AsyncGenerator, Optional

from bridge.constants import (
    DEFAULT_HARD_WARN_TOKENS,
    compute_soft_warn_tokens,
    parse_context_window_tokens,
)
from bridge.gemini_sse import build_gemini_chunk, estimate_tokens
from bridge.i18n import get_language, t

from .auto_vision import get_auto_vision_policy
from .config_helpers import persist_config as save_config
from .formatters import format_status_markdown, format_usage_markdown
from .handoff import _fetch_conversation_preview
from .state import ExtensionConnection

logger = logging.getLogger("gemini_bridge")


async def handle_prelock_slash(
    state: Any,
    directive: Any,
    raw_text: str,
    model_alias: str,
) -> Optional[AsyncGenerator[Dict[str, Any], None]]:
    """Return an async generator if directive is handled without acquiring turn_lock, else None."""
    cmd = directive.command
    if cmd not in {"status", "context", "usage", "model", "think", "mode", "history", "vision"}:
        return None

    async def _gen():
        if cmd == "status":
            md = format_status_markdown(state)
            yield build_gemini_chunk(
                md, finish_reason="STOP",
                usage_metadata={"promptTokenCount": estimate_tokens(raw_text), "candidatesTokenCount": estimate_tokens(md), "totalTokenCount": estimate_tokens(raw_text) + estimate_tokens(md)},
                model_version=model_alias,
            )
            return

        if cmd == "context":
            sess = state.snapshot()["session"]
            pol = state.get_context_guard_policy()
            md = (
                "### Context & Memory (`/context`)\n"
                f"- **当前会话占用**: `{sess['turn_count']}` 轮 · `{sess['tool_card_count']}` 工具卡 · "
                f"`~{sess['est_total_tokens']:,} / {sess['hard_warn_tokens']:,}` tokens (`{sess['context_pct']}%`, `{sess['guard_level']}`)\n"
                f"- **自动压缩滚存**: `{'开启' if pol['auto_handoff'] else '关闭'}`（阈值 `{pol['auto_handoff_threshold_pct']}%`，`/compact threshold <30-95>`）\n"
                f"- **原文留存比例**: 最近 `{pol['retain_recent_pct']}%` 原文保留 + 更早 `{100 - pol['retain_recent_pct']}%` 压缩（`/compact retain <0-40>`）\n"
                f"- **旧会话处理**: 本地归档 `{'开启' if pol['archive_old_chat'] else '关闭'}` · 交接后删旧网页 `{'开启' if pol['delete_old_chat_after_handoff'] else '关闭'}`\n"
                f"- **启动自动续接**: `{'开启' if pol['auto_resume_last_chat'] else '关闭'}`（`/compact resume on|off`）\n"
                "- **快捷操作**: `/compact` 立即压缩并开新会话 · `/clear` 清空开新对话 · `/resume` 切历史"
            )
            yield build_gemini_chunk(md, finish_reason="STOP", model_version=model_alias)
            return

        if cmd == "vision":
            async for ch in _handle_vision(state, directive.arg.strip(), model_alias):
                yield ch
            return

        ext: Optional[ExtensionConnection] = state.get_active_extension()
        if cmd == "usage":
            official_override = None
            if ext is not None:
                try:
                    resp = await state.send_ext_request(ext, {"type": "FETCH_OFFICIAL_USAGE"}, timeout_s=35.0)
                    if resp and resp.get("type") == "OFFICIAL_USAGE":
                        official_override = resp
                        state.official_usage[state.active_profile_id()] = resp
                        await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
                except Exception as exc:
                    logger.warning("FETCH_OFFICIAL_USAGE failed: %s", exc)
            yield build_gemini_chunk(format_usage_markdown(state, official_override), finish_reason="STOP", model_version=model_alias)
            return

        if ext is None:
            msg = (
                "**Gemini Web Bridge is not connected to Chrome extension.**\n\n"
                "1. Launch the Gemini Engine window.\n"
                "2. Ensure the `Always Allow + Gemini Bridge` extension is loaded and `https://gemini.google.com/app` is open.\n"
                "3. Run `/status` to verify connection."
            )
            yield build_gemini_chunk(msg, finish_reason="STOP", model_version=model_alias)
            return

        if cmd == "model":
            async for ch in _handle_model(state, ext, directive.arg, model_alias):
                yield ch
            return
        if cmd == "think":
            async for ch in _handle_think(state, ext, directive.arg.strip(), model_alias):
                yield ch
            return
        if cmd == "mode":
            async for ch in _handle_mode(state, ext, directive.arg.strip().lower(), model_alias):
                yield ch
            return
        if cmd == "history":
            async for ch in _handle_history(state, ext, directive.arg.strip(), model_alias):
                yield ch
            return

    return _gen()


async def _handle_model(state: Any, ext: ExtensionConnection, arg: str, model_alias: str):
    if not arg:
        try:
            resp = await state.send_ext_request(ext, {"type": "LIST_MODELS"}, timeout_s=15.0)
            active_m = resp.get("activeModel") or ext.active_model or "Unknown"
            models = resp.get("models") or ext.available_models or []
            lines = [f"**Active Gemini Web Model**: `{active_m}`"]
            if models:
                lines.append("\n**Available Models:**")
                active_tok = active_m.strip().lower()
                for m in models:
                    ml = m.lower()
                    is_active = bool(active_tok and (ml == active_tok or re.search(rf"(?<![a-z0-9]){re.escape(active_tok)}(?![a-z0-9])", ml)))
                    lines.append(f"- `{m}`{' *(active)*' if is_active else ''}")
            if resp.get("error"):
                lines.append(f"\n> Note: {resp['error']}")
            lines.append("\nUse `/model <name>` (fuzzy match, e.g. `/model Neon`) to switch.")
            yield build_gemini_chunk("\n".join(lines), finish_reason="STOP", model_version=model_alias)
        except Exception as exc:
            yield build_gemini_chunk(f"Failed to query models: `{exc}`", finish_reason="STOP", model_version=model_alias)
        return
    try:
        resp = await state.send_ext_request(ext, {"type": "SWITCH_MODEL", "target": arg}, timeout_s=15.0)
        if resp.get("switched"):
            ext.active_model = resp.get("activeModel") or arg
            await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
            yield build_gemini_chunk(f"Switched Gemini Web model to **`{ext.active_model}`**.", finish_reason="STOP", model_version=model_alias)
        else:
            yield build_gemini_chunk(f"Could not switch model to `{arg}`: {resp.get('error') or 'no matching option'}", finish_reason="STOP", model_version=model_alias)
    except Exception as exc:
        yield build_gemini_chunk(f"Model switch failed: `{exc}`", finish_reason="STOP", model_version=model_alias)


async def _handle_think(state: Any, ext: ExtensionConnection, target_lvl: str, model_alias: str):
    try:
        resp = await state.send_ext_request(ext, {"type": "SWITCH_THINKING", "target": target_lvl}, timeout_s=15.0)
        if resp.get("thinkingLevel"):
            ext.thinking_level = str(resp["thinkingLevel"])
            if target_lvl:
                state.config["thinking_level"] = ext.thinking_level
                save_config(state.config)
        if resp.get("activeModel"):
            ext.active_model = str(resp["activeModel"])
        if isinstance(resp.get("levels"), list):
            ext.available_thinking_levels = [str(x) for x in resp["levels"]]
        await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})

        if not target_lvl:
            lines = [f"**Active Thinking Level**: `{ext.thinking_level or 'Default'}` (Model: `{ext.active_model or 'Unknown'}`)"]
            if ext.available_thinking_levels:
                lines.append("\n**Available Thinking Levels:**")
                for lv in ext.available_thinking_levels:
                    lines.append(f"- `{lv}`{' *(active)*' if lv.lower() == (ext.thinking_level or '').lower() else ''}")
            elif resp.get("error"):
                lines.append(f"\n> Note: {resp['error']}")
            lines.append("\nUse `/think low`, `/think medium`, or `/think high` to switch.")
            yield build_gemini_chunk("\n".join(lines), finish_reason="STOP", model_version=model_alias)
        elif resp.get("switched"):
            yield build_gemini_chunk(f"Switched Thinking Level to **`{ext.thinking_level}`** (Model: `{ext.active_model}`).", finish_reason="STOP", model_version=model_alias)
        else:
            yield build_gemini_chunk(f"Could not switch Thinking Level to `{target_lvl}`: {resp.get('error') or 'no matching option'}", finish_reason="STOP", model_version=model_alias)
    except Exception as exc:
        yield build_gemini_chunk(f"Thinking level command failed: `{exc}`", finish_reason="STOP", model_version=model_alias)


async def _handle_mode(state: Any, ext: ExtensionConnection, target_mode: str, model_alias: str):
    if not target_mode:
        yield build_gemini_chunk(
            f"**Active Gemini Web Mode**: `{ext.chat_mode or 'Chat'}` (default: `{state.config.get('gemini_mode', 'chat')}`).\n\nUse `/mode chat` or `/mode task` to switch.",
            finish_reason="STOP", model_version=model_alias,
        )
        return
    if target_mode not in {"chat", "task"}:
        yield build_gemini_chunk(f"Unsupported mode `{target_mode}`. Use `chat` or `task`.", finish_reason="STOP", model_version=model_alias)
        return
    try:
        resp = await state.send_ext_request(ext, {"type": "SWITCH_CHAT_MODE", "target": target_mode}, timeout_s=12.0)
        if resp.get("ok"):
            ext.chat_mode = resp.get("chatMode") or target_mode.title()
            state.config["gemini_mode"] = target_mode
            save_config(state.config)
            await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
            yield build_gemini_chunk(f"Switched Gemini Web mode to **`{ext.chat_mode}`**.", finish_reason="STOP", model_version=model_alias)
        else:
            yield build_gemini_chunk(f"Could not switch mode to `{target_mode}`: {resp.get('error') or 'toggle button not found'}", finish_reason="STOP", model_version=model_alias)
    except Exception as exc:
        yield build_gemini_chunk(f"Mode switch failed: `{exc}`", finish_reason="STOP", model_version=model_alias)


async def _handle_history(state: Any, ext: ExtensionConnection, target_chat: str, model_alias: str):
    lang = get_language(state.config)
    if not target_chat:
        try:
            resp = await state.send_ext_request(ext, {"type": "LIST_CONVERSATIONS"}, timeout_s=15.0)
            items = resp.get("items") or []
            if not items:
                yield build_gemini_chunk(t("srv.history.empty", lang=lang), finish_reason="STOP", model_version=model_alias)
                return
            lines = [t("srv.history.list_header", lang=lang)]
            pid_list = ext.profile_id or state.active_profile_id()
            for idx, it in enumerate(items, start=1):
                mark = t("srv.history.current_mark", lang=lang) if it.get("active") else ""
                ws_tag = ""
                if hasattr(state, "get_conversation_workspace"):
                    ws_p = state.get_conversation_workspace(pid_list, str(it.get("url") or it.get("id") or ""))
                    if ws_p:
                        ws_name = ws_p.rstrip("\\/").split("\\")[-1].split("/")[-1]
                        ws_tag = f"  `[{ws_name}]`"
                lines.append(f"{idx}. **{it.get('title') or it.get('id') or 'Untitled'}**{ws_tag}{mark}")
            lines.append(t("srv.history.list_footer", lang=lang))
            yield build_gemini_chunk("\n".join(lines), finish_reason="STOP", model_version=model_alias)
        except Exception as exc:
            yield build_gemini_chunk(t("srv.history.list_err", lang=lang, exc=exc), finish_reason="STOP", model_version=model_alias)
        return
    try:
        resp = await state.send_ext_request(ext, {"type": "OPEN_CONVERSATION", "target": target_chat}, timeout_s=25.0)
        if not resp.get("ok"):
            yield build_gemini_chunk(t("srv.history.switch_err", lang=lang, err=resp.get("error") or t("srv.history.not_found", lang=lang)), finish_reason="STOP", model_version=model_alias)
            return
        item = resp.get("item") or {}
        state.reset_conversation_state(reason="resumed_conversation")
        resumed_url = str(item.get("url") or ext.url or "")
        pid_h = ext.profile_id or state.active_profile_id()
        if resumed_url and hasattr(state, "restore_session_metrics_for_conv"):
            state.restore_session_metrics_for_conv(pid_h, resumed_url)
        ctx_stats = resp.get("contextStats")
        if isinstance(ctx_stats, dict) and int(ctx_stats.get("turns") or 0) > 0:
            state.session.turn_count = max(state.session.turn_count, int(ctx_stats.get("turns") or 0))
            state.session.est_input_tokens = max(state.session.est_input_tokens, int(ctx_stats.get("estInTokens") or 0))
            state.session.est_output_tokens = max(state.session.est_output_tokens, int(ctx_stats.get("estOutTokens") or 0))
            state.session.tool_card_count = max(state.session.tool_card_count, int(ctx_stats.get("toolCards") or 0))
        resumed_title = str(item.get("title") or target_chat)
        preview_items = await _fetch_conversation_preview(state, ext, limit=4, ctx_stats=ctx_stats)
        if resumed_url:
            ext.url = resumed_url
            cg_h = state.config.get("context_guard") or {}
            t_card_h = int(cg_h.get("est_tokens_per_tool_card") or 2000)
            hard_h = max(1, int(cg_h.get("hard_warn_tokens") or DEFAULT_HARD_WARN_TOKENS))
            pct_h = min(100, int(round(state.session.total_est_tokens(t_card_h) / hard_h * 100)))
            state.record_last_session(
                pid_h, ext.url, resumed_title,
                turns=state.session.turn_count,
                ctx_pct=1 if (state.session.turn_count > 0 and pct_h == 0) else pct_h,
                preview=preview_items,
                est_in=state.session.est_input_tokens,
                est_out=state.session.est_output_tokens,
                tool_cards=state.session.tool_card_count,
            )
        state.last_resumed_session = {"ok": True, "title": resumed_title, "url": resumed_url, "turns": state.session.turn_count, "preview": preview_items, "ts": time.time()}
        await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
        ws_note = ""
        if resumed_url and hasattr(state, "get_conversation_workspace"):
            rec_ws = state.get_conversation_workspace(pid_h, resumed_url)
            if rec_ws:
                ws_note = f"\n- **归属工作区**：`{rec_ws}`（如当前终端目录不同，可 `/cd \"{rec_ws}\"` 对齐）"
        p_lines = ["\n**最近对话摘录：**"] + [f"- **{'你' if pm.get('role') == 'user' else 'Gemini'}**: {pm.get('text', '')}" for pm in preview_items] if preview_items else []
        yield build_gemini_chunk(t("srv.history.switched", lang=lang, title=resumed_title) + ws_note + ("\n" + "\n".join(p_lines) if p_lines else ""), finish_reason="STOP", model_version=model_alias)
    except Exception as exc:
        yield build_gemini_chunk(t("srv.history.switch_err", lang=lang, err=exc), finish_reason="STOP", model_version=model_alias)


async def handle_handoff_config_subcmd(state: Any, arg_str: str, model_alias: str) -> Optional[dict]:
    """Handle `/handoff status|window|threshold|retain|auto|archive|delete|resume` and return a chunk or None."""
    parts = arg_str.split()
    sub = parts[0].lower() if parts else ""
    if sub not in {"status", "config", "window", "budget", "limit", "threshold", "retain", "auto", "archive", "delete", "resume"}:
        return None
    cg_cfg = state.config.setdefault("context_guard", {})
    hard_now = max(1, int(cg_cfg.get("hard_warn_tokens") or DEFAULT_HARD_WARN_TOKENS))
    hard_lbl = f"{hard_now // 1000000}M" if hard_now % 1000000 == 0 else f"{hard_now // 1000}K"
    if sub in {"status", "config"}:
        pol = state.get_context_guard_policy()
        trig_k = int(round(hard_now * (pol["auto_handoff_threshold_pct"] / 100.0) / 1000.0))
        msg = (
            "### 记忆与滚存交接策略 (`context_guard`)\n"
            f"- **上下文窗口基准**: `{hard_lbl}` tokens（当前阈值 `{pol['auto_handoff_threshold_pct']}%` ≈ `{trig_k}K`，`/compact window 250k|500k|1m`）\n"
            f"- **自动滚存**: `{'开启' if pol['auto_handoff'] else '关闭'}` (`/handoff auto on|off`)\n"
            f"- **自动触发阈值**: `{pol['auto_handoff_threshold_pct']}%` (`/handoff threshold 30~95`)\n"
            f"- **最近原文留存比例**: `{pol['retain_recent_pct']}%`（其余 {100 - pol['retain_recent_pct']}% 压缩，`/handoff retain 0~40`）\n"
            f"- **旧会话本地归档**: `{'开启' if pol['archive_old_chat'] else '关闭'}` (`/handoff archive on|off`)\n"
            f"- **交接后删除旧网页会话**: `{'开启' if pol['delete_old_chat_after_handoff'] else '关闭'}` (`/handoff delete on|off`)\n"
            f"- **启动默认续接上次会话**: `{'开启' if pol['auto_resume_last_chat'] else '关闭'}` (`/handoff resume on|off`)"
        )
        return build_gemini_chunk(msg, finish_reason="STOP", model_version=model_alias)

    val_raw = parts[1].strip().lower() if len(parts) >= 2 else ""
    if sub in {"window", "budget", "limit"}:
        parsed_w = parse_context_window_tokens(val_raw)
        if parsed_w is None:
            return build_gemini_chunk(
                "用法: `/compact window 250k`（省配额） / `/compact window 500k`（Pro 均衡） / `/compact window 1m`（极限长窗）",
                finish_reason="STOP",
                model_version=model_alias,
            )
        cg_cfg["hard_warn_tokens"] = parsed_w
        cg_cfg["soft_warn_tokens"] = compute_soft_warn_tokens(parsed_w)
        save_config(state.config)
        await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
        pol = state.get_context_guard_policy()
        w_lbl = f"{parsed_w // 1000000}M" if parsed_w % 1000000 == 0 else f"{parsed_w // 1000}K"
        trig_k = int(round(parsed_w * (pol["auto_handoff_threshold_pct"] / 100.0) / 1000.0))
        return build_gemini_chunk(
            f"已将上下文窗口基准调整为 **`{w_lbl}`**（当前自动滚存阈值 `{pol['auto_handoff_threshold_pct']}%` ≈ **`{trig_k}K`**）。",
            finish_reason="STOP",
            model_version=model_alias,
        )
    if sub in {"threshold", "retain"}:
        m_num = re.search(r"(\d+)", val_raw)
        if not m_num:
            return build_gemini_chunk(f"用法: `/handoff {sub} <数值>`", finish_reason="STOP", model_version=model_alias)
        if sub == "threshold":
            v = max(30, min(95, int(m_num.group(1))))
            cg_cfg["auto_handoff_threshold_pct"] = v
            out = f"已将自动滚存阈值调整为 **`{v}%`**。"
        else:
            v = max(0, min(40, int(m_num.group(1))))
            cg_cfg["retain_recent_pct"] = v
            out = f"已将原文留存比例调整为 **`{v}%`**（更早 {100 - v}% 上文自动压缩）。"
        save_config(state.config)
        await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
        return build_gemini_chunk(out, finish_reason="STOP", model_version=model_alias)

    bool_map = {
        "auto": ("auto_handoff", "自动滚存交接"),
        "archive": ("archive_old_chat", "旧会话本地归档"),
        "delete": ("delete_old_chat_after_handoff", "交接后自动删除网页旧会话"),
        "resume": ("auto_resume_last_chat", "启动默认续接上次会话"),
    }
    if val_raw not in {"on", "off", "true", "false", "1", "0"}:
        return build_gemini_chunk(f"用法: `/handoff {sub} on` 或 `/handoff {sub} off`", finish_reason="STOP", model_version=model_alias)
    flag = val_raw in {"on", "true", "1"}
    key_name, label_zh = bool_map[sub]
    cg_cfg[key_name] = flag
    save_config(state.config)
    await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
    return build_gemini_chunk(f"已{'开启' if flag else '关闭'} **{label_zh}**。", finish_reason="STOP", model_version=model_alias)


async def _handle_vision(state: Any, arg: str, model_alias: str):
    """Handle /vision [status|on|off|interrupt on|off|hops <1-8>]."""
    pol = get_auto_vision_policy(state)
    av_cfg = state.config.setdefault("auto_vision", dict(pol))
    parts = [p for p in arg.split() if p]
    sub = parts[0].lower() if parts else "status"

    if sub in {"status", "info"}:
        extra_str = ", ".join(f"`{r}`" for r in pol["extra_roots"]) if pol["extra_roots"] else "仅当前工作区 + `media/`"
        md = (
            "### Auto-Vision 自动看图续跑 (`/vision`)\n"
            f"- **总开关**: `{'开启' if pol['enabled'] else '关闭'}`（`/vision on|off`）\n"
            f"- **流式自动中断**: `{'开启' if pol['auto_interrupt'] else '关闭'}`（聚合等待 `{pol['collect_window_s']}s`，未停则自动点击 Stop 并贴图续跑，`/vision interrupt on|off`）\n"
            f"- **单轮最大连续看图**: `{pol['max_hops']}` 轮（`/vision hops <1-8>`）\n"
            f"- **允许读取目录**: {extra_str}\n"
            "- **模型触发协议**: 模型单独成行输出 `[[VIEW_IMAGE: 相对或绝对路径.png]]` 即可自动贴图并继续会话"
        )
        yield build_gemini_chunk(md, finish_reason="STOP", model_version=model_alias)
        return

    if sub in {"on", "off", "true", "false", "1", "0"}:
        flag = sub in {"on", "true", "1"}
        av_cfg["enabled"] = flag
        save_config(state.config)
        await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
        yield build_gemini_chunk(f"已{'开启' if flag else '关闭'} **Auto-Vision 自动看图续跑**。", finish_reason="STOP", model_version=model_alias)
        return

    if sub == "interrupt":
        val = parts[1].lower() if len(parts) >= 2 else ""
        if val not in {"on", "off", "true", "false", "1", "0"}:
            yield build_gemini_chunk("用法: `/vision interrupt on` 或 `/vision interrupt off`", finish_reason="STOP", model_version=model_alias)
            return
        flag = val in {"on", "true", "1"}
        av_cfg["auto_interrupt"] = flag
        save_config(state.config)
        await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
        yield build_gemini_chunk(f"已{'开启' if flag else '关闭'} **Auto-Vision 流式自动中断**。", finish_reason="STOP", model_version=model_alias)
        return

    if sub == "hops":
        val = parts[1] if len(parts) >= 2 else ""
        m_num = re.search(r"(\d+)", val)
        if not m_num:
            yield build_gemini_chunk("用法: `/vision hops <1-8>`", finish_reason="STOP", model_version=model_alias)
            return
        hops = max(1, min(8, int(m_num.group(1))))
        av_cfg["max_hops"] = hops
        save_config(state.config)
        await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
        yield build_gemini_chunk(f"已将单次任务最大自动看图续跑轮数设为 **`{hops}`**。", finish_reason="STOP", model_version=model_alias)
        return

    yield build_gemini_chunk(
        "用法: `/vision [status|on|off|interrupt on|off|hops <1-8>]`",
        finish_reason="STOP",
        model_version=model_alias,
    )
