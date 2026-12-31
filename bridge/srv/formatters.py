"""Status, usage, and context-guard Markdown formatters for Gemini Web Local Bridge."""

from __future__ import annotations

from typing import Any, Dict, Optional

from bridge.constants import DEFAULT_HARD_WARN_TOKENS


def format_status_markdown(state: Any) -> str:
    snap = state.snapshot()
    ext, sess, mcp, usage = snap["extension"], snap["session"], state.resolve_prefix_settings(), snap["usage"]
    official, r5, td, notice = usage.get("official") or {}, usage["rolling_5h"], usage["today"], usage.get("quota_notice")
    lines = [
        "### Gemini Web Bridge Status",
        f"- **Bridge**: healthy (`127.0.0.1:{state.config.get('port', 18765)}`, uptime {snap['uptime_s']}s)",
        f"- **Extension WS**: {'connected' if snap['extension_connected'] else 'DISCONNECTED'}",
        f"- **Active Profile**: `{snap['active_profile']}`",
        f"- **Active Gemini Web Model**: `{(ext or {}).get('active_model') or 'Unknown'}` | **Thinking Level**: `{(ext or {}).get('thinking_level') or 'Default'}` | **Mode**: `{(ext or {}).get('chat_mode') or 'Chat'}`",
        f"- **Active Tab**: `{(ext or {}).get('url') or 'None'}`",
        f"- **MCP Prefix**: mode=`{mcp.get('mode', 'always')}`, app=`{mcp.get('app_name', 'Local Shell Mcp')}`, trigger_chip=`{mcp.get('trigger_chip', True)}`",
        f"- **Session Context**: {sess['turn_count']} turns, {sess['tool_card_count']} tool cards, ~{sess['est_total_tokens']:,} est tokens (`{sess['guard_level']}`)",
        f"- **Local Ledger**: 5h={r5['turns']} turns / ~{r5['est_tokens']:,} tok | Today={td['turns']} turns / ~{td['est_tokens']:,} tok",
    ]
    if official.get("currentPct") is not None or official.get("weeklyPct") is not None:
        lines.append(
            f"- **Official Usage Limits**: Current={official.get('currentPct', '?')}% ({official.get('currentReset') or 'n/a'}) | "
            f"Weekly={official.get('weeklyPct', '?')}% ({official.get('weeklyReset') or 'n/a'})"
        )
    if notice:
        lines.append(f"- **Quota Notice**: {notice.get('message')}")
    aa = (ext or {}).get("aa_stats") or {}
    lines.append(f"- **Always Allow Clicks**: today={aa.get('todayClicks', 0)}, total={aa.get('totalClicks', 0)} | **Saved Media**: {snap['media_count']}")
    return "\n".join(lines)


def format_usage_markdown(state: Any, official_override: Optional[Dict[str, Any]] = None) -> str:
    usage = state.summarize_usage()
    off, r5, td, notice = official_override or usage.get("official") or {}, usage["rolling_5h"], usage["today"], usage.get("quota_notice")
    lines = [f"### Usage Report (`profile={usage['profile_id']}`)"]
    if off and (off.get("currentPct") is not None or off.get("weeklyPct") is not None):
        lines.append("#### Official Gemini Web Usage Limits")
        cur_pct = f"{off['currentPct']}% used" if off.get("currentPct") is not None else "n/a"
        wk_pct = f"{off['weeklyPct']}% used" if off.get("weeklyPct") is not None else "n/a"
        lines.append(f"- **Current usage**: `{cur_pct}` ({off.get('currentReset') or 'reset time unavailable'})")
        lines.append(f"- **Weekly limit**: `{wk_pct}` ({off.get('weeklyReset') or 'reset time unavailable'})")
        lines.append(f"- *Synced at*: `{off.get('fetchedAt', '')}`")
    else:
        note = off.get("note") or off.get("error") or "Not yet synced (click Refresh in Companion UI or ensure signed into Gemini Web)."
        lines.append(f"#### Official Gemini Web Usage Limits\n- {note}")
    if notice:
        lines.append(f"- **Active Rate-Limit Banner**: {notice.get('message')}")
    lines.append("#### Local Per-Profile Ledger")
    lines.append(f"- **Last 5 hours**: {r5['turns']} turns, {r5['tool_cards']} tool cards, ~{r5['est_tokens']:,} est tokens")
    for model_name, stats in r5["by_model"].items():
        lines.append(f"  - `{model_name}`: {stats['turns']} turns, {stats['tool_cards']} tools, ~{stats['est_tokens']:,} tok")
    lines.append(f"- **Today**: {td['turns']} turns, {td['tool_cards']} tool cards, ~{td['est_tokens']:,} est tokens")
    for model_name, stats in td["by_model"].items():
        lines.append(f"  - `{model_name}`: {stats['turns']} turns, {stats['tool_cards']} tools, ~{stats['est_tokens']:,} tok")
    return "\n".join(lines)


def context_guard_footer(state: Any) -> str:
    cg = state.config.get("context_guard") or {}
    policy = state.get_context_guard_policy()
    t_per_card = int(cg.get("est_tokens_per_tool_card") or 2000)
    est_total = state.session.total_est_tokens(t_per_card)
    hard_tok = int(cg.get("hard_warn_tokens") or DEFAULT_HARD_WARN_TOKENS)
    ctx_pct = int(round(est_total / max(1, hard_tok) * 100))
    thr_pct = int(policy["auto_handoff_threshold_pct"])
    if est_total >= hard_tok:
        return f"\n\n> [上下文已达高负载：~{est_total // 1000}K ({ctx_pct}%) / {state.session.turn_count} 轮 — 强烈建议执行 `/compact` 压缩滚存到新对话]"
    if ctx_pct >= thr_pct:
        if policy["auto_handoff"]:
            return f"\n\n> [上下文已达自动滚存阈值 {thr_pct}%（当前 {ctx_pct}% / {state.session.turn_count} 轮），下一条消息将自动保留最近 {policy['retain_recent_pct']}% 原文 + 压缩更早上文并交接到新会话]"
        return f"\n\n> [上下文已达 {ctx_pct}%（阈值 {thr_pct}% / {state.session.turn_count} 轮）— 可运行 `/compact` 滚存交接，或执行 `/compact auto on` 开启自动滚存]"
    if ctx_pct >= max(25, thr_pct - 15):
        return f"\n\n> [上下文：~{est_total // 1000}K ({ctx_pct}%) / {state.session.turn_count} 轮 — 可随时运行 `/compact` 压缩滚存]"
    return ""
