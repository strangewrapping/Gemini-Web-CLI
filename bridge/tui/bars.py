"""Bottom status bars, approval banner, thinking overlay, and cached prompt_toolkit theme factory."""

from __future__ import annotations

import shutil
import time
from typing import Any, Callable, Dict

from prompt_toolkit.formatted_text import StyleAndTextTuples
from prompt_toolkit.styles import Style as PTStyle
from prompt_toolkit.utils import get_cwidth

from bridge.i18n import get_language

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
    if not sess.pending_approval.get("active"):
        return []
    tname = str(sess.pending_approval.get("toolName") or "MCP Tool")
    detail = str(sess.pending_approval.get("detail") or "")
    short_d = f" ({detail[:42]})" if detail else ""
    is_lt = sess.cli_mod.get_ui_theme() == "light"
    is_en = get_language() == "en"
    if is_lt:
        bg = "bg:#fef3c7"
        return [
            (f"{bg} bold #92400e", " ⚠  Approval: " if is_en else " ⚠  等待审批: "),
            (f"{bg} bold #111827", tname),
            (f"{bg} #52525b", short_d),
            (f"{bg} #b45309", "  —  "),
            (f"{bg} bold #047857", "[y] Allow once" if is_en else "[y] 允许一次"),
            (f"{bg} #71717a", " · "),
            (f"{bg} bold #2563eb", "[a] Always" if is_en else "[a] 始终允许"),
            (f"{bg} #71717a", " · "),
            (f"{bg} bold #dc2626", "[n] Deny " if is_en else "[n] 拒绝 "),
        ]
    bg = "bg:#3b2606"
    return [
        (f"{bg} bold #fbbf24", " ⚠  Approval: " if is_en else " ⚠  等待审批: "),
        (f"{bg} bold #f8fafc", tname),
        (f"{bg} #cbd5e1", short_d),
        (f"{bg} #fbbf24", "  —  "),
        (f"{bg} bold #4ade80", "[y] Allow once" if is_en else "[y] 允许一次"),
        (f"{bg} #94a3b8", " · "),
        (f"{bg} bold #38bdf8", "[a] Always" if is_en else "[a] 始终允许"),
        (f"{bg} #94a3b8", " · "),
        (f"{bg} bold #f87171", "[n] Deny " if is_en else "[n] 拒绝 "),
    ]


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
            lbl_a = "Redirecting… " if steering else ("Aborting… " if is_en else "正在打断… ")
            right = [(f"bold {pal['accent']}", f"{st_ch} {lbl_a}")]
        elif confirming:
            right = [(f"bold {pal['accent']}", "⚠  Press Esc/Ctrl+C again to abort " if is_en else "⚠  再按一次 Esc/Ctrl+C 确认打断 ")]
        else:
            lbl = f"{phase} ({elapsed}s)"
            right = [(f"bold {st_col}", st_ch), (pal["text"], f" {lbl}")]
            if q_cnt > 0:
                right.append((f"bold {pal['cyan']}", f" · Queued {q_cnt}" if is_en else f" · 排队 {q_cnt}"))
            if detail:
                left_w_est = sum(max(0, get_cwidth(ch)) for _, txt in left for ch in txt)
                avail = max(12, cols - left_w_est - len(lbl) - (32 if q_cnt > 0 else 22))
                if avail >= 14:
                    right.append((pal["muted"], " · " + sess.cli_mod._truncate_for_cols(detail, avail)))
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
        right = [(pal["muted"], "paste again to expand (再次粘贴可展开全文) ")]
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
        raw_think = ext.get("thinking_level") or (str((cfg or {}).get("thinking_level") or "") if mode.lower() == "chat" else "")
        think_badge = format_think_badge(raw_think) or ("Default" if is_en else "默认")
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
        hard_tok = max(1, int(sess_st.get("hard_warn_tokens") or 250000))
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
