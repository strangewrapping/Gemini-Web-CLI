"""Startup banner, pixel emblem, resumed-session card, help panel, and trace viewer."""

from __future__ import annotations

import os
import re
import select
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from rich.cells import cell_len
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from bridge.features import APP_VERSION, MIN_EXTENSION_VERSION, is_extension_outdated, read_cached_update_status
from bridge.i18n import get_language, t

from .cli_completer import get_slash_commands
from .cli_theme import _read_solo_lsm_badge, _truncate_for_cols, format_model_display, get_ui_theme, theme_colors


def _render_emblem_lines() -> list[Text]:
    """Render a 10x8 retro GameBoy-style pocket console (4 terminal rows)."""
    bitmap = [
        ".LLLLLLLL.",
        "LDDDDDDDDV",
        "LDPBCCBBDV",
        "LDBBWWBBDV",
        "LDDDDDDDDV",
        "LVKVVVVVMV",
        "LKKKVVVMVV",
        ".VKVVVVV..",
    ]
    palette = {
        "L": "#8b7ec8", "V": "#5b4b8a", "D": "#241d42", "B": "#0c1938",
        "C": "#22d3ee", "W": "#f8fafc", "P": "#f472b6", "M": "#f472b6", "K": "#090b14",
    }
    rows: list[Text] = []
    for y in range(0, len(bitmap), 2):
        t_row = Text()
        for ch_t, ch_b in zip(bitmap[y], bitmap[y + 1]):
            ct, cb = palette.get(ch_t), palette.get(ch_b)
            if ct and cb:
                t_row.append("█" if ct == cb else "▀", style=ct if ct == cb else f"{ct} on {cb}")
            elif ct:
                t_row.append("▀", style=ct)
            elif cb:
                t_row.append("▄", style=cb)
            else:
                t_row.append(" ")
        rows.append(t_row)
    return rows


def render_resumed_session_card(
    title: str,
    turns: int,
    ctx_pct: int,
    preview: Optional[list[Dict[str, Any]]] = None,
    *,
    width: Optional[int] = None,
    syncing: bool = False,
) -> list[Text]:
    term_w = width if width is not None else max(60, shutil.get_terminal_size((96, 30)).columns - 2)
    max_body_cols = max(32, min(term_w - 15, 76))
    is_en = get_language() == "en"
    clean_title = _truncate_for_cols(title or ("Last Session" if is_en else "最近会话"), max(20, max_body_cols - 18))
    pal = theme_colors()
    hdr_lbl = ("Resuming Last Session" if syncing else "Resumed Last Session") if is_en else ("正在续接上次会话" if syncing else "已续接上次会话")
    stat_str = (
        f"  ({turns} turns / {ctx_pct}%{' · syncing…' if syncing else ''})"
        if is_en
        else f"  ({turns} 轮 / {ctx_pct}%{' · 同步中…' if syncing else ''})"
    )
    lines: list[Text] = [
        Text.assemble(
            ("  ┌─ ", pal["border"]),
            (hdr_lbl, f"bold {pal['text']}"),
            ("  ·  ", pal["border"]),
            (clean_title, pal["cyan"] if get_ui_theme() == "light" else pal["purple"]),
            (stat_str, pal["muted"]),
        )
    ]
    if preview:
        for item in preview[-4:]:
            role = str(item.get("role") or "user")
            raw_txt = re.sub(r"\s+", " ", str(item.get("text") or "")).strip()
            if not raw_txt:
                continue
            txt = _truncate_for_cols(raw_txt, max_body_cols)
            if role == "user":
                lines.append(Text.assemble(("  │ ", pal["border"]), ("You    " if is_en else "你     ", f"bold {pal['accent']}"), (txt, pal["text"])))
            else:
                lines.append(Text.assemble(("  │ ", pal["border"]), ("Gemini ", f"bold {pal['cyan']}"), (txt, pal["text_sec"])))
    else:
        lines.append(Text.assemble(("  │ ", pal["border"]), ("Context ready — continue typing directly" if is_en else "历史上下文已就绪，可直接继续对话", pal["muted"])))
    lines.append(
        Text.assemble(
            ("  └─ ", pal["border"]),
            ("/clear", f"bold {pal['text']}"), (" new chat  ·  " if is_en else " 开启空白新对话  ·  ", pal["muted"]),
            ("/resume", f"bold {pal['text']}"), (" history  ·  " if is_en else " 切换历史  ·  ", pal["muted"]),
            ("/compact", f"bold {pal['text']}"), (" compact" if is_en else " 压缩滚存", pal["muted"]),
        )
    )
    return lines


def print_banner(console: Console, base_url: str, st: Optional[Dict[str, Any]], *, project_root: Optional[Path] = None) -> None:
    cli_mod = sys.modules.get("bridge.cli")
    root = project_root or (getattr(cli_mod, "PROJECT_ROOT", None) if cli_mod is not None else None) or Path(__file__).resolve().parent.parent
    ext = (st or {}).get("extension") or {}
    cfg = (st or {}).get("config") if isinstance((st or {}).get("config"), dict) else {}
    sess = (st or {}).get("session") if isinstance((st or {}).get("session"), dict) else {}
    is_en = get_language(cfg) == "en"

    model = format_model_display(ext.get("active_model"))
    is_auto_model = model.lower() == "gemini auto"
    raw_think = str(ext.get("thinking_level") or "").strip() if ext else str(cfg.get("thinking_level") or "").strip()
    if not raw_think and is_auto_model:
        raw_think = "auto"
    think_map = (
        {"low": "Low", "medium": "Med", "high": "High", "auto": "Auto", "低": "Low", "中": "Med", "高": "High", "自动": "Auto"}
        if is_en
        else {"low": "低", "medium": "中", "high": "高", "auto": "自动"}
    )
    think_lbl = think_map.get(raw_think.strip().lower(), raw_think.strip()) if raw_think else ""
    think = (f" · Think:{think_lbl}" if is_en else f" · 思考:{think_lbl}") if think_lbl else ""
    default_mode = str(cfg.get("gemini_mode") or "chat").title()
    sess_turns = int(sess.get("turn_count") or 0)
    mode = default_mode if (sess_turns == 0 and default_mode in {"Chat", "Task"}) else (ext.get("chat_mode") or default_mode)
    profile = (st or {}).get("active_profile") or "default"
    lsm_badge = _read_solo_lsm_badge()
    if lsm_badge and is_en:
        lsm_badge = "MCP Fixed" if "固定" in lsm_badge else "MCP Tunnel"

    sub_parts = [f"{model}{think}", mode, f"profile:{profile}"] + ([lsm_badge] if lsm_badge else [])
    cg = cfg.get("context_guard") if isinstance(cfg.get("context_guard"), dict) else {}
    auto_resume = bool(cg.get("auto_resume_last_chat", True))
    auto_handoff = bool(cg.get("auto_handoff", True))
    thr_pct = int(cg.get("auto_handoff_threshold_pct", 60))
    retain_pct = int(cg.get("retain_recent_pct", 15))
    del_old = bool(cg.get("delete_old_chat_after_handoff", False))
    if is_en:
        handoff_tag = f"Auto-compact {thr_pct}% · Keep {retain_pct}% · {'Delete old' if del_old else 'Keep old web'}" if auto_handoff else f"Manual compact · Keep {retain_pct}% recent"
    else:
        handoff_tag = f"自动滚存 {thr_pct}% · 留 {retain_pct}% 原文 · {'删旧网页' if del_old else '留旧网页'}" if auto_handoff else f"手动滚存 · 留 {retain_pct}% 原文"

    pal = theme_colors()
    meta_lines = [
        Text.assemble(("Gemini Web Bridge ", f"bold {pal['text']}"), (f"v{APP_VERSION}", pal["muted"]), ("  ·  ", pal["border"]), (base_url, pal["dim"])),
        Text(" · ".join(sub_parts), style=pal["text_sec"]),
        Text.assemble(("Workspace  " if is_en else "工作区  ", pal["muted"]), (str(Path.cwd()), pal["text"])),
        Text.assemble(("Memory     " if is_en else "记忆    ", pal["muted"]), (handoff_tag, pal["text_sec"])),
    ]
    box_w = min(max(66, shutil.get_terminal_size((96, 30)).columns - 6), 88)
    border_col = pal["border"]
    console.print()
    console.print(Text("  ╔" + "═" * box_w + "╗", style=border_col))
    for art, meta in zip(_render_emblem_lines(), meta_lines):
        inner = Text(" ")
        inner.append_text(art)
        inner.append("   ")
        inner.append_text(meta)
        if cell_len(inner.plain) > box_w:
            inner = Text(_truncate_for_cols(inner.plain, box_w), style=pal["text"])
        pad = max(0, box_w - cell_len(inner.plain))
        row = Text("  ║", style=border_col)
        row.append_text(inner)
        row.append(" " * pad)
        row.append("║", style=border_col)
        console.print(row)
    console.print(Text("  ╚" + "═" * box_w + "╝", style=border_col))

    resumed = sess.get("last_resumed_session") if isinstance(sess.get("last_resumed_session"), dict) else None
    last_s = sess.get("last_session") if isinstance(sess.get("last_session"), dict) else None
    if auto_resume:
        if resumed and resumed.get("ok"):
            r_title = str(resumed.get("title") or ("Last Session" if is_en else "最近会话"))
            for ln in render_resumed_session_card(r_title, int(sess.get("turn_count") or resumed.get("turns") or 0), int(sess.get("context_pct") or 0), resumed.get("preview")):
                console.print(ln)
        elif last_s and isinstance(last_s.get("preview"), list) and last_s.get("preview"):
            raw_t = str(last_s.get("title") or "").strip()
            r_title = raw_t if (raw_t and not re.fullmatch(r"[0-9a-f]{12,}", raw_t, re.I)) else ("Last Session" if is_en else "最近会话")
            for ln in render_resumed_session_card(r_title, int(last_s.get("turns") or 0), int(last_s.get("ctx_pct") or 0), last_s.get("preview"), syncing=True):
                console.print(ln)
        else:
            raw_t = str((last_s or {}).get("title") or "").strip()
            valid_t = raw_t and not re.fullmatch(r"[0-9a-f]{12,}", raw_t, re.I)
            hint_t = (f'"{raw_t}"' if valid_t else "last session") if is_en else (f"「{raw_t}」" if valid_t else "上次会话")
            console.print(
                Text.assemble(
                    ("  · ", pal["accent"]),
                    ((f"Auto-resuming {hint_t}…  " if is_en else f"正在自动续接{hint_t}…  "), pal["text_sec"]),
                    ("/clear", f"bold {pal['text']}"), (" new chat · " if is_en else " 开新对话 · ", pal["muted"]),
                    ("/resume", f"bold {pal['text']}"), (" history" if is_en else " 切换历史", pal["muted"]),
                )
            )
    else:
        console.print(
            Text.assemble(
                ("  · ", pal["muted"]),
                ("Blank chat  " if is_en else "空白新对话  ", pal["text_sec"]),
                ("/resume 1", f"bold {pal['text']}"), (" resume last · " if is_en else " 续接上次 · ", pal["muted"]),
                ("/compact resume on", f"bold {pal['text']}"), (" auto-resume on startup" if is_en else " 开启启动续接", pal["muted"]),
            )
        )

    if is_en:
        console.print(Text.assemble(("  Cmds  ", pal["muted"]), ("/", f"bold {pal['text']}"), (" menu  ", pal["muted"]), ("/compact", f"bold {pal['text']}"), (" compact  ", pal["muted"]), ("/context", f"bold {pal['text']}"), (" ctx  ", pal["muted"]), ("/mcp", f"bold {pal['text']}"), (" tools  ", pal["muted"]), ("/ui", f"bold {pal['text']}"), (" panel  ", pal["muted"]), ("/theme", f"bold {pal['text']}"), (" theme  ", pal["muted"]), ("/clear", f"bold {pal['text']}"), (" new", pal["muted"])))
        console.print(Text.assemble(("  Keys  ", pal["muted"]), ("Shift+Tab", f"bold {pal['text']}"), (" perm  ", pal["muted"]), ("2×Esc", f"bold {pal['text']}"), (" abort  ", pal["muted"]), ("Alt+V/R-Click", f"bold {pal['text']}"), (" file/img  ", pal["muted"]), ("Ctrl+V", f"bold {pal['text']}"), (" paste  ", pal["muted"]), ("Drag+Ctrl+C", f"bold {pal['text']}"), (" copy", pal["muted"])))
    else:
        console.print(Text.assemble(("  命令  ", pal["muted"]), ("/", f"bold {pal['text']}"), (" 菜单  ", pal["muted"]), ("/compact", f"bold {pal['text']}"), (" 压缩  ", pal["muted"]), ("/context", f"bold {pal['text']}"), (" 内存  ", pal["muted"]), ("/mcp", f"bold {pal['text']}"), (" 工具  ", pal["muted"]), ("/ui", f"bold {pal['text']}"), (" 小窗  ", pal["muted"]), ("/theme", f"bold {pal['text']}"), (" 明暗  ", pal["muted"]), ("/clear", f"bold {pal['text']}"), (" 新对话", pal["muted"])))
        console.print(Text.assemble(("  操作  ", pal["muted"]), ("Shift+Tab", f"bold {pal['text']}"), (" 切权限  ", pal["muted"]), ("双击Esc", f"bold {pal['text']}"), (" 打断  ", pal["muted"]), ("Alt+V/右键", f"bold {pal['text']}"), (" 贴图/文件  ", pal["muted"]), ("Ctrl+V", f"bold {pal['text']}"), (" 粘贴折叠  ", pal["muted"]), ("拖选+Ctrl+C", f"bold {pal['text']}"), (" 复制", pal["muted"])))

    cached_upd = read_cached_update_status(root, current_version=APP_VERSION, config=cfg)
    if cached_upd and cached_upd.has_update and cached_upd.latest_version:
        console.print(t("cli.banner.update_available", latest=cached_upd.latest_version, current=APP_VERSION))
    if (st or {}).get("extension_connected") and is_extension_outdated(ext.get("version"), MIN_EXTENSION_VERSION):
        console.print(t("cli.banner.ext_outdated", ext_version=ext.get("version"), min_version=MIN_EXTENSION_VERSION))
    console.print()


def print_help(console: Console) -> None:
    quick_tips = Text.assemble(
        (t("cli.help.quick_start_header"), "bold #60a5fa"),
        (t("cli.help.step1_prefix"), "#cbd5e1"), ("/browser", "bold #7dd3fc"), (t("cli.help.step1_mid"), "#cbd5e1"), ("extension/", "bold #7dd3fc"), (t("cli.help.step1_mid2"), "#cbd5e1"), ("/browser", "bold #7dd3fc"), (t("cli.help.step1_end"), "#cbd5e1"),
        (t("cli.help.step2_prefix"), "#cbd5e1"), ("/web", "bold #7dd3fc"), (t("cli.help.step2_mid1"), "#cbd5e1"), ("@img:", "bold #7dd3fc"), (t("cli.help.step2_mid2"), "#cbd5e1"), ("/history", "bold #7dd3fc"), (t("cli.help.step2_end"), "#cbd5e1"),
        (t("cli.help.step3_prefix"), "#cbd5e1"), ("/ui", "bold #7dd3fc"), (t("cli.help.step3_mid"), "#cbd5e1"), ("local-shell-mcp", "bold #c084fc"), (t("cli.help.step3_end"), "#cbd5e1"),
        (t("cli.help.step4_prefix"), "#cbd5e1"),
        ("Ctrl+T", "bold #facc15"), (t("cli.help.sc_trace"), "#94a3b8"),
        ("F2 / Ctrl+O", "bold #facc15"), (t("cli.help.sc_hide"), "#94a3b8"),
        ("Ctrl+C", "bold #facc15"), (t("cli.help.sc_abort"), "#94a3b8"),
        ("Shift+Enter / Ctrl+J / Alt+Enter", "bold #facc15"), (t("cli.help.sc_newline"), "#94a3b8"),
    )
    console.print(Panel(quick_tips, title=t("cli.help.panel_title"), border_style="#334155", padding=(0, 1)))

    tbl = Table(title=t("cli.help.table_title"), border_style="#334155", header_style="bold #93c5fd")
    tbl.add_column(t("cli.help.col_command"), style="bold #60a5fa", no_wrap=True)
    tbl.add_column(t("cli.help.col_description"), style="#e2e8f0")
    for cmd, desc in get_slash_commands():
        tbl.add_row(cmd, desc)
    for m_cmd, m_key in [
        ("@file:<path>", "cli.help.mention_file"),
        ("@dir:<path>", "cli.help.mention_dir"),
        ("@repo", "cli.help.mention_repo"),
        ("@git", "cli.help.mention_git"),
        ("@img:<path>", "cli.help.mention_img"),
        ("@video:<path>", "cli.help.mention_video"),
        ("?", "cli.help.mention_q"),
    ]:
        tbl.add_row(m_cmd, t(m_key))
    console.print(tbl)


def print_full_trace(console: Console, steps: list[str], elapsed_s: int) -> None:
    if not steps:
        console.print(t("cli.trace.none_session"))
        return
    console.print()
    console.print(Text.assemble(Text("✦ ", style="bold #4285f4"), (f"Thinking Trajectory ({elapsed_s}s · {len(steps)} steps)", "bold #94a3b8")))
    for step in steps:
        console.print(Text.assemble(("│ ", "#475569"), (step, "italic #94a3b8")))
    console.print()


def _parse_posix_trace_key(fd: int, *, read_fn=os.read, select_fn=select.select, esc_timeout_s: float = 0.05) -> str:
    first = read_fn(fd, 1)
    if not first or first in (b"\x14", b"\r", b"\n", b"q", b"Q", b" "):
        return "exit"
    if first == b"\x1b":
        ready, _, _ = select_fn([fd], [], [], esc_timeout_s)
        if not ready:
            return "exit"
        second = read_fn(fd, 1)
        if second in (b"[", b"O"):
            ready2, _, _ = select_fn([fd], [], [], esc_timeout_s)
            if not ready2:
                return "noop"
            seq = first + second + read_fn(fd, 1)
            if seq in (b"\x1b[D", b"\x1b[A", b"\x1bOD", b"\x1bOA"):
                return "prev"
            if seq in (b"\x1b[C", b"\x1b[B", b"\x1bOC", b"\x1bOB"):
                return "next"
    return "noop"


def show_trace_overlay(turn_history: list[Dict[str, Any]], start_idx: Optional[int] = None) -> None:
    valid = [item for item in turn_history if item.get("steps")]
    if not valid:
        return
    pos = (len(valid) - 1) if start_idx is None else max(0, min(len(valid) - 1, start_idx))
    posix_fd, posix_old_attrs = None, None
    if os.name != "nt":
        import termios
        import tty
        try:
            posix_fd = sys.stdin.fileno()
            posix_old_attrs = termios.tcgetattr(posix_fd)
            tty.setraw(posix_fd)
        except Exception:
            posix_fd = posix_old_attrs = None

    sys.stdout.write("\033[?1049h")
    sys.stdout.flush()
    try:
        while True:
            turn = valid[pos]
            steps = turn.get("steps") or []
            nav_hint = t("cli.trace.overlay_nav", pos=pos + 1, total=len(valid)) if len(valid) > 1 else ""
            sys.stdout.write("\033[H\033[2J")
            sys.stdout.write(
                f"\033[1;38;2;66;133;244m✦\033[0m \033[1;38;2;226;232;240m{t('cli.trace.overlay_title', turn_no=int(turn.get('turn_no') or (pos + 1)))}\033[0m "
                f"\033[38;2;148;163;184m({int(turn.get('elapsed_s') or 1)}s · {len(steps)} steps){nav_hint}\033[0m\r\n"
            )
            if turn.get("prompt"):
                sys.stdout.write(f"\033[38;2;96;165;250m❯ \033[38;2;226;232;240m{turn['prompt']}\033[0m\r\n")
            sys.stdout.write("\033[38;2;51;65;85m" + "─" * 64 + "\033[0m\r\n\r\n")
            for idx, s in enumerate(steps, start=1):
                sys.stdout.write(f"\033[38;2;71;85;105m  {idx:>2}. │ \033[3;38;2;203;213;225m{s}\033[0m\r\n")
            sys.stdout.write(f"\r\n\033[38;2;100;116;139m{t('cli.trace.overlay_footer')}\033[0m")
            sys.stdout.flush()
            if os.name == "nt":
                import msvcrt
                ch = msvcrt.getwch()
                if ch in ("\x00", "\xe0"):
                    ext_ch = msvcrt.getwch()
                    if ext_ch in ("K", "H"):
                        pos = (pos - 1) % len(valid)
                    elif ext_ch in ("M", "P"):
                        pos = (pos + 1) % len(valid)
                elif ch in ("\x14", "\x1b", "\r", "\n", "q", "Q", " "):
                    break
            else:
                if posix_fd is None:
                    break
                action = _parse_posix_trace_key(posix_fd)
                if action == "prev":
                    pos = (pos - 1) % len(valid)
                elif action == "next":
                    pos = (pos + 1) % len(valid)
                elif action == "exit":
                    break
    except Exception:
        pass
    finally:
        if posix_fd is not None and posix_old_attrs is not None:
            try:
                import termios
                termios.tcsetattr(posix_fd, termios.TCSADRAIN, posix_old_attrs)
            except Exception:
                pass
        sys.stdout.write("\033[?1049l")
        sys.stdout.flush()
