"""Per-turn UI helpers: single-line tool rows, refusal diagnostics, settlement footer, LSM watcher."""

from __future__ import annotations

import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from bridge.constants import get_lsm_standalone_root
from bridge.gemini_sse import estimate_tokens
from bridge.i18n import get_language

_REFUSAL_RE = re.compile(
    r"(?:我只会生成文本.{0,24}(?:超出|程序逻辑|无法|不能)"
    r"|我只是一个(?:文本\s*AI|语言模型).{0,24}(?:没法帮到你|无法满足|不具备这方面的|超出了我的)"
    r"|由于程序代码(?:的)?局限.{0,16}(?:没法办到|无法做到|做不到|不能)"
    r"|我无法提供这方面的帮助.{0,20}语言模型"
    r"|I(?:'m| am) (?:just )?a (?:text-based AI|language model).{0,40}(?:can't help|outside of my capabilities)"
    r"|I can only generate text.{0,40}(?:outside|beyond|cannot|can't))",
    re.IGNORECASE,
)


_THOUGHT_NOISE_RE = re.compile(
    r"^(?:正在连接|connecting to|connected to|local\s*shell\s*mcp|gemini\s*(?:said|[说說]))\b",
    re.IGNORECASE,
)


def is_canned_refusal(text: str) -> bool:
    s = (text or "").strip()
    return bool(s and len(s) <= 180 and _REFUSAL_RE.search(s))


def record_thought_steps(thought_buf: str) -> List[str]:
    seen: set[str] = set()
    steps: List[str] = []
    for raw_ln in thought_buf.splitlines():
        ln = raw_ln.strip()
        if not ln or re.match(r"^thinking(\s+it\s+through)?\.{0,3}$", ln, re.IGNORECASE):
            continue
        if ln not in seen:
            seen.add(ln)
            steps.append(ln)
    return steps


def render_thought_milestone_lines(
    steps: List[str],
    *,
    is_light: bool,
    is_en: bool,
    truncate_fn: Any,
    max_visible: int = 12,
) -> List[str]:
    """Render a live rolling window of the latest thought milestones."""
    filtered = [s for s in steps if s and not _THOUGHT_NOISE_RE.match(s)]
    if not filtered:
        return []
    c_m = "\033[38;2;124;58;237m  · \033[38;2;100;100;110m" if is_light else "\033[38;2;168;85;247m  · \033[38;2;148;163;184m"
    c_dim = "\033[38;2;113;113;122m" if is_light else "\033[38;2;100;116;139m"
    lines: List[str] = []
    if len(filtered) > max_visible:
        hidden_n = len(filtered) - max_visible
        hdr = (
            f"  … {hidden_n} earlier steps collapsed (latest {max_visible} · Ctrl+T expand all)"
            if is_en
            else f"  … 已折叠前面 {hidden_n} 步（实时同步最新 {max_visible} 步 · Ctrl+T 展开全部）"
        )
        lines.append(f"{c_dim}{hdr}\033[0m")
        visible = filtered[-max_visible:]
    else:
        visible = filtered
    for st in visible:
        short_m = truncate_fn(st, 86)
        lines.append(f"{c_m}{short_m}\033[0m")
    return lines


def format_lsm_busy_detail(call_count: int, last_thought: str = "") -> str:
    base = f"Local Shell Mcp #{call_count}"
    th = str(last_thought or "").strip()
    if th and not _THOUGHT_NOISE_RE.match(th):
        return f"{base} · {th}"
    return base


def emit_tool_event(sess: Any, b_ev: Dict[str, Any], started_at: float, emitted_tool_keys: set[str]) -> None:
    status = str(b_ev.get("status") or "running")
    tool_id = str(b_ev.get("toolId") or "t1")
    app_name = str(b_ev.get("appName") or "Local Shell Mcp")
    tool_name = str(b_ev.get("toolName") or "MCP Tool")
    detail = str(b_ev.get("detail") or "").strip()
    ev_key = f"{tool_id}|{status}|{tool_name}|{detail[:60]}"
    if ev_key in emitted_tool_keys:
        return
    emitted_tool_keys.add(ev_key)

    t_bid = f"tool_{int(started_at * 1000)}_{tool_id}"
    is_lt = sess.cli_mod.get_ui_theme() == "light"
    is_en = get_language() == "en"
    c_dim = "38;2;113;113;122" if is_lt else "38;2;148;163;184"
    c_hi = "1;38;2;24;24;27" if is_lt else "1;38;2;248;250;252"
    short_detail = f"  \033[{c_dim}m{detail[:84]}\033[0m" if detail else ""

    if status == "pending_approval":
        sess.pending_approval.update({
            "active": True, "toolName": tool_name, "appName": app_name, "detail": detail, "selected_idx": 0,
        })
        if is_lt:
            ap_hdr = "\033[1;38;2;180;83;9;48;2;254;243;199m ⚠  Approve \033[0m" if is_en else "\033[1;38;2;180;83;9;48;2;254;243;199m ⚠  等待确认 \033[0m"
        else:
            ap_hdr = "\033[1;38;2;251;191;36;48;2;59;38;6m ⚠  Approve \033[0m" if is_en else "\033[1;38;2;251;191;36;48;2;59;38;6m ⚠  等待确认 \033[0m"
        ap_hint = "  \033[38;2;113;113;122m(↑/↓ 选择 · Enter 确认)\033[0m" if not is_en else "  \033[38;2;113;113;122m(↑/↓ select · Enter)\033[0m"
        sess.transcript.upsert_block(t_bid, [f"  {ap_hdr}  \033[{c_hi}m{tool_name}\033[0m{short_detail}{ap_hint}"])
        with sess.busy_lock:
            sess.busy_state["phase"] = "等待审批"
            sess.busy_state["detail"] = f"{tool_name} (↑/↓ 选择 · Enter 确认)"
    elif status == "blocked_readonly":
        sess.pending_approval.update({
            "active": True, "toolName": tool_name, "appName": app_name, "detail": detail, "selected_idx": 2,
        })
        c_ro = "1;38;2;37;99;235" if is_lt else "1;38;2;56;189;248"
        sess.transcript.upsert_block(
            t_bid,
            [f"  \033[{c_ro}m🔒 只读拦截\033[0m  \033[{c_hi}m{tool_name}\033[0m{short_detail}  \033[{c_dim}m(↑/↓ 选择 · Enter 确认)\033[0m"],
        )
        with sess.busy_lock:
            sess.busy_state["phase"] = "只读拦截"
            sess.busy_state["detail"] = f"{tool_name} (↑/↓ 选择 · Enter 确认)"
    elif status == "done":
        if sess.pending_approval.get("active") and sess.pending_approval.get("toolName") == tool_name:
            sess.pending_approval["active"] = False
        c_ok = "38;2;4;120;87" if is_lt else "38;2;74;222;128"
        sess.transcript.upsert_block(t_bid, [f"  \033[{c_ok}m✓\033[0m  \033[{c_dim}m{tool_name}\033[0m{short_detail}"])
    else:
        if sess.pending_approval.get("active") and sess.pending_approval.get("toolName") == tool_name:
            sess.pending_approval["active"] = False
        c_run = "38;2;37;99;235" if is_lt else "38;2;56;189;248"
        run_lbl = "running…" if is_en else "执行中…"
        sess.transcript.upsert_block(t_bid, [f"  \033[{c_run}m⚙  \033[{c_hi}m{tool_name}\033[0m  \033[{c_dim}m{run_lbl}\033[0m{short_detail}"])
        with sess.busy_lock:
            sess.busy_state["phase"] = "Tool"
            sess.busy_state["detail"] = f"{tool_name}" + (f" · {detail[:48]}" if detail else "")
    sess.invalidate()


def emit_settlement_and_hints(
    sess: Any,
    prepared: str,
    ans_md: str,
    total_elapsed: float,
    last_usage_meta: Optional[Dict[str, Any]],
    *,
    had_error: bool = False,
    chip_fallback: bool = False,
) -> None:
    ans_clean = ans_md.strip()
    if is_canned_refusal(ans_clean):
        had_error = True
        is_lt = sess.cli_mod.get_ui_theme() == "light"
        is_en = get_language() == "en"
        w_col = "38;2;180;83;9" if is_lt else "38;2;251;191;36"
        m_col = "38;2;82;82;91" if is_lt else "38;2;148;163;184"
        if is_en:
            reason = (
                "MCP @chip fell back to plain text on cold load — retry once."
                if chip_fallback
                else "Google backend refusal, MCP cold-handshake timeout, or ~5m Neon High limit — retry once, /think medium, or /clear."
            )
            tip = f"\033[1;{w_col}m  ⚠  Gemini Web fallback detected\033[0m \033[{m_col}m({reason})\033[0m"
        else:
            if chip_fallback:
                extra_t = "（刚才 @Local Shell Mcp 芯片未挂上、降级成了纯文本，重发一次即可命中已缓存的扩展菜单）"
            elif total_elapsed >= 120:
                extra_t = f"（本轮耗时 {int(total_elapsed)}s，疑似首包 MCP 冷握手或 Neon 高思考 5 分钟后端超时，建议重发一次或切 /think medium）"
            else:
                extra_t = "（Google 网页端模型兜底拒答，并非桥接断连；可重发一次、切 /think medium 或 /clear 摆脱旧上下文惯性）"
            tip = f"\033[1;{w_col}m  ⚠  触发了 Gemini 网页端官方兜底拒答\033[0m \033[{m_col}m{extra_t}\033[0m"
        sess.transcript.append_ansi_lines("")
        sess.transcript.append_ansi_lines(tip)

    if total_elapsed >= 60.0:
        mins = int(total_elapsed // 60)
        dur_str = f"{mins}m{total_elapsed - mins * 60:.1f}s"
    else:
        dur_str = f"{total_elapsed:.1f}s"
    done_clock = time.strftime("%H:%M:%S")
    in_tok = int((last_usage_meta or {}).get("promptTokenCount") or estimate_tokens(prepared))
    out_tok = int((last_usage_meta or {}).get("candidatesTokenCount") or estimate_tokens(ans_md))
    tool_cnt = int((last_usage_meta or {}).get("toolCardCount") or 0)
    tot_tok = int((last_usage_meta or {}).get("totalTokenCount") or (in_tok + out_tok))
    is_light = sess.cli_mod.get_ui_theme() == "light"
    is_en = get_language() == "en"
    if had_error:
        done_badge = " ⚠  Incomplete " if is_en else " ⚠  任务未完成 "
    else:
        done_badge = " ✓ Done " if is_en else " ✓ 任务已完成 "
    dur_lbl = dur_str if is_en else f"耗时 {dur_str}"
    tok_lbl = f"~{tot_tok:,} tok" if is_en else f"本轮 ~{tot_tok:,} tok"
    if tool_cnt > 0:
        io_lbl = (
            f"(in {in_tok:,} / out {out_tok:,} / {tool_cnt} tools)"
            if is_en
            else f"(入 {in_tok:,} / 出 {out_tok:,} / 工具 {tool_cnt} 次)"
        )
    else:
        io_lbl = f"(in {in_tok:,} / out {out_tok:,})" if is_en else f"(入 {in_tok:,} / 出 {out_tok:,})"
    if is_light:
        badge_ansi = "1;38;2;180;83;9;48;2;254;243;199" if had_error else "1;38;2;4;120;87;48;2;220;252;231"
        line = (
            f"\033[{badge_ansi}m{done_badge}\033[0m  "
            f"\033[1;38;2;24;24;27m{done_clock}\033[0m  \033[38;2;161;161;170m·\033[0m  "
            f"\033[1;38;2;37;99;235m{dur_lbl}\033[0m  \033[38;2;161;161;170m·\033[0m  "
            f"\033[1;38;2;190;24;93m{tok_lbl}\033[0m \033[38;2;100;100;110m{io_lbl}\033[0m"
        )
    else:
        badge_ansi = "1;38;2;251;191;36;48;2;59;38;6" if had_error else "1;38;2;74;222;128;48;2;12;41;32"
        line = (
            f"\033[{badge_ansi}m{done_badge}\033[0m  "
            f"\033[1;38;2;248;250;252m{done_clock}\033[0m  \033[38;2;100;116;139m·\033[0m  "
            f"\033[1;38;2;56;189;248m{dur_lbl}\033[0m  \033[38;2;100;116;139m·\033[0m  "
            f"\033[1;38;2;244;114;182m{tok_lbl}\033[0m \033[38;2;148;163;184m{io_lbl}\033[0m"
        )
    sess.transcript.append_ansi_lines("")
    sess.transcript.append_ansi_lines(line)
    sess.transcript.append_ansi_lines("")


def start_lsm_status_watcher(sess: Any, stop_ev: threading.Event) -> None:
    """Update bottom status bar (never transcript) when standalone LSM executes calls."""
    lsm_root = get_lsm_standalone_root(respect_pytest=True)
    if lsm_root is None:
        return
    lsm_log = lsm_root / "logs" / "lsm.err.log"
    if not lsm_log.is_file():
        return

    def _watch() -> None:
        call_count = 0
        try:
            pos = lsm_log.stat().st_size
        except Exception:
            return
        while not stop_ev.wait(0.35):
            try:
                sz = lsm_log.stat().st_size
                if sz < pos:
                    pos = 0
                if sz <= pos:
                    continue
                with lsm_log.open("r", encoding="utf-8", errors="replace") as fh:
                    fh.seek(pos)
                    chunk = fh.read()
                    pos = fh.tell()
                for raw_l in chunk.splitlines():
                    if "Processing request of type CallToolRequest" in raw_l:
                        call_count += 1
                        with sess.busy_lock:
                            sess.busy_state["phase"] = "Tool"
                            sess.busy_state["lsm_calls"] = call_count
                            last_th = str(sess.busy_state.get("last_thought") or "")
                            sess.busy_state["detail"] = format_lsm_busy_detail(call_count, last_th)
                        sess.invalidate()
                    elif "Processing request of type ListToolsRequest" in raw_l and call_count == 0:
                        with sess.busy_lock:
                            if sess.busy_state["phase"] in {"", "Working", "Thinking"} and not sess.busy_state.get("last_thought"):
                                sess.busy_state["detail"] = "Local Shell Mcp connected"
                        sess.invalidate()
            except Exception:
                continue

    threading.Thread(target=_watch, daemon=True).start()
