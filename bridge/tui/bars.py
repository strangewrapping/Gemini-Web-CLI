"""Bottom status bars, approval banner, thinking overlay, and cached prompt_toolkit theme factory."""

from __future__ import annotations

import shutil
import time
from typing import Any, Callable, Dict

from prompt_toolkit.formatted_text import StyleAndTextTuples
from prompt_toolkit.mouse_events import MouseEvent, MouseEventType
from prompt_toolkit.styles import Style as PTStyle
from prompt_toolkit.utils import get_cwidth

from bridge.constants import DEFAULT_HARD_WARN_TOKENS
from bridge.i18n import get_language

from .commands import resolve_approval_async
from .retheme import format_think_badge


def get_inline_hint_text(sess: Any) -> str:
    buf = sess.input_buffer
    if buf is None:
        return ""
    raw = buf.text.lstrip()
    if not raw.startswith("/"):
        return ""
    head = raw.split(" ", 1)[0].lower()
    hints = getattr(sess.cli_mod, "SLASH_INLINE_HINTS", {})
    if head in hints:
        return hints[head]
    if len(raw) >= 2 and " " not in raw:
        for k, v in hints.items():
            if k.startswith(head):
                return v
    return ""


def build_approval_bar(sess: Any) -> StyleAndTextTuples:
    """Render a Claude-Code / Codex-style 3-option interactive approval selector (5 rows)."""
    if not sess.pending_approval.get("active"):
        return []
    cols = max(56, shutil.get_terminal_size((100, 30)).columns)
    tname = str(sess.pending_approval.get("toolName") or "MCP Tool")
    app_name = str(sess.pending_approval.get("appName") or "Local Shell Mcp")
    detail = str(sess.pending_approval.get("detail") or "").strip()
    sel_idx = int(sess.pending_approval.get("selected_idx") or 0) % 3
    is_lt = sess.cli_mod.get_ui_theme() == "light"
    is_en = get_language() == "en"

    options = (
        [
            ("allow_once", "1. Allow once", "Run this tool call once"),
            ("always_allow", "2. Always allow", "Allow this tool for the rest of the session"),
            ("deny", "3. Deny", "Reject this tool call and inform the model"),
        ]
        if is_en
        else [
            ("allow_once", "1. 允许一次", "仅本次执行该工具调用"),
            ("always_allow", "2. 始终允许", "当前会话内自动放行此类工具"),
            ("deny", "3. 拒绝执行", "阻止本次调用并告知模型"),
        ]
    )

    if is_lt:
        bg_panel = "bg:#fdf6e3"
        bg_sel = "bg:#e0e7ff"
        c_rule = "#d97706"
        c_hdr = "bold #b45309"
        c_tool = "bold #111827"
        c_meta = "#71717a"
        c_ptr = "bold #2563eb"
        c_opt_sel = ["bold #047857", "bold #2563eb", "bold #dc2626"]
        c_opt_dim = "#27272a"
        c_desc_sel = "#3730a3"
        c_desc_dim = "#71717a"
    else:
        bg_panel = "bg:#141126"
        bg_sel = "bg:#241f4a"
        c_rule = "#7c3aed"
        c_hdr = "bold #fbbf24"
        c_tool = "bold #f8fafc"
        c_meta = "#94a3b8"
        c_ptr = "bold #f472b6"
        c_opt_sel = ["bold #4ade80", "bold #38bdf8", "bold #f87171"]
        c_opt_dim = "#cbd5e1"
        c_desc_sel = "#e2e8f0"
        c_desc_dim = "#64748b"

    def _make_click_handler(opt_idx: int, action_key: str):
        def _handler(mouse_event: MouseEvent):
            if mouse_event.event_type == MouseEventType.MOUSE_UP:
                sess.pending_approval["selected_idx"] = opt_idx
                resolve_approval_async(sess, action_key)
                return None
            return NotImplemented
        return _handler

    def _pad_to_cols(frags: StyleAndTextTuples, fill_style: str, handler=None) -> StyleAndTextTuples:
        used = sum(max(0, get_cwidth(ch)) for _, txt, *_ in frags for ch in txt)
        rem = max(0, cols - used)
        if rem > 0:
            frags.append((fill_style, " " * rem, handler) if handler else (fill_style, " " * rem))
        return frags

    out: StyleAndTextTuples = [(f"{bg_panel} {c_rule}", "─" * cols), ("", "\n")]

    hdr_hint = "↑/↓ select · Enter confirm · 1-3" if is_en else "↑/↓ 选择 · Enter 确认 · 1-3 快捷"
    short_d = f" · {detail[:34]}" if detail else ""
    hdr_left: StyleAndTextTuples = [
        (f"{bg_panel} {c_hdr}", "  ⚠  Tool approval · " if is_en else "  ⚠  等待权限确认 · "),
        (f"{bg_panel} {c_tool}", tname),
        (f"{bg_panel} {c_meta}", f" ({app_name}{short_d})"),
    ]
    left_w = sum(max(0, get_cwidth(ch)) for _, txt in hdr_left for ch in txt)
    hint_w = sum(max(0, get_cwidth(ch)) for ch in hdr_hint) + 2
    gap = cols - left_w - hint_w
    if gap >= 2:
        hdr_left.append((bg_panel, " " * gap))
        hdr_left.append((f"{bg_panel} {c_meta}", hdr_hint + "  "))
    else:
        _pad_to_cols(hdr_left, bg_panel)
    out.extend(hdr_left)
    out.append(("", "\n"))

    for idx, (act_key, label, desc) in enumerate(options):
        is_sel = idx == sel_idx
        row_bg = bg_sel if is_sel else bg_panel
        h = _make_click_handler(idx, act_key)
        ptr = "  ❯ " if is_sel else "    "
        lbl_style = f"{row_bg} {c_opt_sel[idx]}" if is_sel else f"{row_bg} {c_opt_dim}"
        desc_style = f"{row_bg} {c_desc_sel}" if is_sel else f"{row_bg} {c_desc_dim}"
        pad_lbl = max(2, 16 - sum(max(0, get_cwidth(ch)) for ch in label))
        row: StyleAndTextTuples = [
            (f"{row_bg} {c_ptr}" if is_sel else row_bg, ptr, h),
            (lbl_style, label, h),
            (row_bg, " " * pad_lbl, h),
            (desc_style, desc, h),
        ]
        _pad_to_cols(row, row_bg, h)
        out.extend(row)
        if idx < len(options) - 1:
            out.append(("", "\n"))
    return out


def build_workspace_bar(sess: Any) -> StyleAndTextTuples:
    cols = max(40, shutil.get_terminal_size((100, 30)).columns)
    pal = sess.cli_mod.theme_colors()
    ws_path = str(sess.feature_router.cwd)
    left: StyleAndTextTuples = [(pal["muted"], "  "), (pal["text_sec"], ws_path)]
    right: StyleAndTextTuples = []
    if sess.is_busy():
        with sess.busy_lock:
            phase = str(sess.busy_state["phase"] or "Thinking")
            detail = str(sess.busy_state["detail"] or "")
            elapsed = max(0, int(time.monotonic() - float(sess.busy_state["started_at"] or time.monotonic())))
            aborting = sess.busy_state["abort"].is_set()
            steering = bool(sess.busy_state.get("steering"))
        frames = ["▙", "▛", "▜", "▟"]
        colors = (
            ["#2563eb", "#7c3aed", "#ff2e88", "#0891b2"]
            if sess.cli_mod.get_ui_theme() == "light"
            else ["#38bdf8", "#818cf8", "#c084fc", "#f472b6"]
        )
        idx_f = int(time.monotonic() * 7) % len(frames)
        st_ch, st_col = frames[idx_f], colors[idx_f]
        confirming = (not aborting) and (time.monotonic() <= sess.abort_confirm_until)
        is_en = get_language() == "en"
        with sess.queue_lock:
            q_cnt = len(sess.pending_queue)
        if aborting:
            lbl_a = ("Redirecting… " if is_en else "正在插话改向… ") if steering else ("Aborting… " if is_en else "正在打断… ")
            right = [(f"bold {pal['accent']}", f"{st_ch} {lbl_a}")]
        elif confirming:
            right = [(f"bold {pal['accent']}", "⚠  Press Esc/Ctrl+C again to abort " if is_en else "⚠  再按一次 Esc/Ctrl+C 确认打断 ")]
        else:
            zh_phase_map = {
                "Thinking": "思考中",
                "Generating": "生成中",
                "Working": "处理中",
                "Reconnecting": "重连中",
                "Tool": "调用工具",
            }
            phase_disp = phase if is_en else zh_phase_map.get(phase, phase)
            lbl = f"{phase_disp} ({elapsed}s)"
            right = [(f"bold {st_col}", st_ch), (pal["text"], f" {lbl}")]
            if q_cnt > 0:
                right.append((f"bold {pal['cyan']}", f" · Queued {q_cnt}" if is_en else f" · 排队 {q_cnt}"))
            if detail:
                left_w_est = sum(max(0, get_cwidth(ch)) for _, txt in left for ch in txt)
                avail = max(12, cols - left_w_est - len(lbl) - (42 if q_cnt > 0 else 22))
                if avail >= 14:
                    right.append((pal["muted"], " · " + sess.cli_mod._truncate_for_cols(detail, avail)))
            if q_cnt > 0:
                right.append((pal["dim"], " (Alt+U undo · Alt+S steer · 2×Esc) " if is_en else " (Alt+U撤回 · Alt+S插话 · 双击Esc) "))
            else:
                right.append((pal["dim"], " (Alt+S steer · 2×Esc) " if is_en else " (Alt+S插话 · 双击Esc) "))
    elif sess.transcript.has_selection():
        is_en = get_language() == "en"
        right = [(f"bold {pal['cyan']}", "Selected · Ctrl+C copy / Esc clear " if is_en else "已选中文本 · 按 Ctrl+C 复制 / Esc 取消 ")]
    elif (
        sess.paste.last_collapsed["chip"]
        and (time.monotonic() - float(sess.paste.last_collapsed["ts"])) <= 6.0
        and sess.input_buffer is not None
        and sess.paste.last_collapsed["chip"] in sess.input_buffer.text
    ):
        right = [(pal["muted"], "paste again to expand " if get_language() == "en" else "再次粘贴可展开全文 ")]
    else:
        hint = get_inline_hint_text(sess)
        if hint:
            left_w_est = sum(max(0, get_cwidth(ch)) for _, txt in left for ch in txt)
            avail = max(16, cols - left_w_est - 10)
            right = [(pal["muted"], sess.cli_mod._truncate_for_cols(hint, avail) + " ")]

    left_w = sum(max(0, get_cwidth(ch)) for _, txt in left for ch in txt)
    right_w = sum(max(0, get_cwidth(ch)) for _, txt in right for ch in txt)
    pad = cols - left_w - right_w
    if right and pad >= 2:
        return left + [("", " " * pad)] + right
    if left_w > cols - 2:
        return [(pal["muted"], "  "), (pal["text_sec"], sess.cli_mod._truncate_for_cols(ws_path, max(16, cols - 4)))]
    return left


def build_status_bar(sess: Any) -> StyleAndTextTuples:
    with sess.state_lock:
        st = sess.state_cache.get("data")
        mcp_live = dict(getattr(sess, "mcp_status", None) or {})
    busy = sess.is_busy()
    cols = max(40, shutil.get_terminal_size((100, 30)).columns)
    pal = sess.cli_mod.theme_colors()

    cfg = (st or {}).get("config") if isinstance(st, dict) else {}
    perm = str((cfg or {}).get("permission_mode") or "ask").lower()
    is_en = get_language() == "en"
    perm_map = (
        {"readonly": (f"bold {pal['cyan']}", "[RO]"), "ask": (f"bold {pal['accent']}", "[Ask]"), "auto": (f"bold {pal['ok']}", "[Auto]")}
        if is_en
        else {"readonly": (f"bold {pal['cyan']}", "[只读]"), "ask": (f"bold {pal['accent']}", "[询问]"), "auto": (f"bold {pal['ok']}", "[自动]")}
    )
    p_style, p_label = perm_map.get(perm, perm_map["ask"])

    left: StyleAndTextTuples = [("", "  "), (p_style, p_label)]
    if not st or not st.get("ok"):
        left.extend([(pal["dim"], " · "), (pal["err"], "Offline" if is_en else "离线")])
    else:
        ext = st.get("extension") or {}
        model = sess.cli_mod.format_model_display(ext.get("active_model"))
        default_mode = str((cfg or {}).get("gemini_mode") or "chat").title()
        mode = ext.get("chat_mode") or default_mode
        is_auto_model = model.lower() == "gemini auto"
        raw_think = str(ext.get("thinking_level") or "").strip()
        if not raw_think and not ext and mode.lower() == "chat":
            raw_think = str((cfg or {}).get("thinking_level") or "").strip()
        think_badge = format_think_badge(raw_think) or (("Auto" if is_en else "自动") if is_auto_model else ("Default" if is_en else "默认"))
        think_prefix = "Think:" if is_en else "思考:"
        left.extend([
            (pal["dim"], " · "),
            (f"bold {pal['text']}", model),
            (pal["dim"], " · "),
            (pal["text_sec"], mode),
            (pal["dim"], " · "),
            (pal["text_sec"], f"{think_prefix}{think_badge}"),
            (pal["muted"], "  (Shift+Tab)"),
        ])

    now_t = time.monotonic()
    if sess.toast_state["text"] and now_t < sess.toast_state["until"]:
        right: StyleAndTextTuples = [(f"bold {pal['ok']}", str(sess.toast_state["text"]) + " ")]
    elif not sess.transcript.follow_bottom:
        right = [(f"bold {pal['warn']}", "↑ Scrolled (End) " if is_en else "↑ 已滚动 (End回底) ")]
    elif st and st.get("ok"):
        connected = bool(st.get("extension_connected"))
        sess_st = st.get("session") or {}
        off = (st.get("usage") or {}).get("official") or {}
        dot_s = (
            (pal["err"], "●Off" if is_en else "●断开")
            if not connected
            else ((pal["warn"], "●Gen" if is_en else "●生成") if (busy or sess_st.get("busy")) else (pal["ok"], "●"))
        )
        turns = int(sess_st.get("turn_count") or 0)
        est_tok = int(sess_st.get("est_total_tokens") or 0)
        hard_tok = max(1, int(sess_st.get("hard_warn_tokens") or DEFAULT_HARD_WARN_TOKENS))
        ctx_pct = int(sess_st.get("context_pct")) if sess_st.get("context_pct") is not None else min(100, round(est_tok / hard_tok * 100))
        if turns > 0 and ctx_pct == 0:
            ctx_pct = 1
        thr_pct = int(sess_st.get("auto_handoff_threshold_pct") or 60)
        ctx_col = pal["err"] if ctx_pct >= max(thr_pct + 15, 85) else (pal["warn"] if ctx_pct >= thr_pct else pal["cyan"])
        right = [dot_s, (f"bold {ctx_col}", f" {turns}t/{ctx_pct}%" if is_en else f" {turns}轮/{ctx_pct}%")]
        cur_pct = off.get("currentPct")
        if isinstance(cur_pct, (int, float)):
            cur_rem = max(0, int(100 - cur_pct))
            q_col = pal["err"] if cur_rem <= 15 else (pal["warn"] if cur_rem <= 40 else pal["ok"])
            right.extend([(pal["dim"], " · "), (q_col, f"{cur_rem}% left" if is_en else f"余{cur_rem}%")])
        mcp_st_name = str(mcp_live.get("state") or "").lower()
        if mcp_st_name in {"disabled", "warm", "cold", "web_missing", "auth_expired", "offline"}:
            lsm_ws = str(mcp_live.get("workspace_root") or "").strip().rstrip("\\/").lower()
            cli_ws = str(getattr(getattr(sess, "feature_router", None), "cwd", "") or "").strip().rstrip("\\/").lower()
            ws_mismatch = bool(mcp_st_name in {"warm", "cold"} and lsm_ws and cli_ws and lsm_ws != cli_ws)
            web_chip_st = str(mcp_live.get("web_chip_state") or "unknown").lower()
            if mcp_st_name == "disabled":
                m_col, m_lbl = pal["muted"], ("●MCP Off" if is_en else "●MCP已关")
            elif ws_mismatch:
                m_col, m_lbl = pal["warn"], ("●MCP Dir≠" if is_en else "●MCP目录错位")
            elif mcp_st_name == "warm":
                m_col, m_lbl = pal["ok"], ("●MCP Live" if is_en else "●MCP可用")
            elif mcp_st_name == "cold":
                if web_chip_st == "present":
                    m_col, m_lbl = pal["cyan"], ("●MCP Ready" if is_en else "●MCP就绪")
                else:
                    m_col, m_lbl = pal["warn"], ("●MCP Check" if is_en else "●MCP未检测")
            elif mcp_st_name == "web_missing":
                m_col, m_lbl = pal["err"], ("●MCP Missing" if is_en else "●MCP网页缺失")
            elif mcp_st_name == "auth_expired":
                m_col, m_lbl = pal["err"], ("●MCP Reauth" if is_en else "●MCP需重授权")
            else:
                m_col, m_lbl = pal["err"], ("●MCP Down" if is_en else "●MCP离线")
            right.extend([(pal["dim"], " · "), (m_col, m_lbl)])
        else:
            lsm_badge = sess.cli_mod._read_solo_lsm_badge()
            if lsm_badge:
                short_lsm = ("MCP" if "固定" in lsm_badge else "MCP-Tmp") if is_en else ("MCP固定" if "固定" in lsm_badge else "MCP临时")
                right.extend([(pal["dim"], " · "), (pal["accent"], short_lsm)])
        right.append((pal["muted"], " "))
    else:
        right = [(pal["muted"], "/help ")]

    left_w = sum(max(0, get_cwidth(ch)) for _, txt in left for ch in txt)
    right_w = sum(max(0, get_cwidth(ch)) for _, txt in right for ch in txt)
    pad = cols - left_w - right_w
    return (left + [("", " " * pad)] + right) if pad >= 2 else left


def build_trace_overlay_text(sess: Any) -> StyleAndTextTuples:
    if not sess.turn_history:
        return [("#94a3b8", "暂无思考轨迹")]
    idx = max(0, min(len(sess.turn_history) - 1, sess.trace_overlay_idx))
    turn = sess.turn_history[idx]
    steps = turn.get("steps") or []
    elapsed_s = int(turn.get("elapsed_s") or 1)
    prompt_s = str(turn.get("prompt") or "").splitlines()[0][:72]
    nav = f"  [{idx + 1}/{len(sess.turn_history)}]" if len(sess.turn_history) > 1 else ""
    frags: StyleAndTextTuples = [
        ("bold #60a5fa", f" ✦ 思考轨迹 · 第 {turn.get('turn_no', idx + 1)} 轮"),
        ("#94a3b8", f" ({elapsed_s}s · {len(steps)} steps){nav}\n"),
        ("#7dd3fc", f" ❯ {prompt_s}\n"),
        ("#3f4654", " " + "─" * 64 + "\n\n"),
    ]
    for i, s in enumerate(steps, start=1):
        frags.append(("#7c3aed", f"  {i:>2}. │ "))
        frags.append(("#dbeafe", f"{s}\n"))
    frags.append(("#6b7294", "\n  ←/→ 切换轮次  ·  Esc / Ctrl+T / Enter 关闭"))
    return frags


def create_pt_style_factory(cli_mod: Any) -> Callable[[], PTStyle]:
    """Return a DynamicStyle getter that caches PTStyle per theme (prevents full-screen flicker)."""
    cache: Dict[str, PTStyle] = {}

    def _build() -> PTStyle:
        t_key = cli_mod.get_ui_theme()
        cached = cache.get(t_key)
        if cached is not None:
            return cached
        pal = cli_mod.theme_colors(t_key)
        built = PTStyle.from_dict(
            {
                "": f"bg:{pal['bg']} {pal['fg']}",
                "rule": f"bg:{pal['bg']} {pal['rule']}",
                "prompt": f"bg:{pal['bg']} bold {pal['accent']}",
                "statusbar": f"bg:{pal['bg']} {pal['text_sec']}",
                "overlay": f"bg:{pal['overlay_bg']} {pal['text']}",
                "overlay-frame": f"bg:{pal['overlay_bg']} {pal['border']}",
                "frame.border": pal["border"],
                "frame.label": f"bold {pal['accent']}",
                "completion-menu": f"bg:{pal['menu_bg']} {pal['menu_fg']}",
                "completion-menu.completion": f"noreverse bg:{pal['menu_bg']} {pal['menu_fg']}",
                "completion-menu.completion.current": f"noreverse bg:{pal['menu_cur_bg']} {pal['menu_cur_fg']} bold",
                "completion-menu.meta.completion": f"noreverse bg:{pal['menu_meta_bg']} {pal['menu_meta_fg']}",
                "completion-menu.meta.completion.current": f"noreverse bg:{pal['menu_meta_cur_bg']} {pal['menu_meta_cur_fg']}",
                "scrollbar.background": f"bg:{pal['menu_meta_bg']}",
                "scrollbar.button": f"bg:{pal['border']}",
            }
        )
        cache[t_key] = built
        return built

    return _build
