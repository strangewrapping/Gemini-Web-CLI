"""Local slash-command execution, permission toggles, and approval actions for the TUI."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import httpx

from bridge.constants import VALID_PERMISSION_MODES
from bridge.i18n import available_languages, get_language, t
from bridge.media_store import classify_media_kind

from .clipboard import clipboard_set
from .media_cards import emit_file_download_card, emit_image_preview_card


def set_permission_mode_sync(sess: Any, mode: str, *, silent: bool = False) -> None:
    m = mode.strip().lower()
    if m not in VALID_PERMISSION_MODES:
        return
    labels = {
        "readonly": ("#38bdf8", "[只读]", "只读分析"),
        "ask": ("#f472b6", "[询问]", "每次询问"),
        "auto": ("#34d399", "[自动]", "自动放行"),
    }
    col, tag, desc = labels[m]
    try:
        r = sess.client.post(f"{sess.base_url}/api/permission", json={"mode": m}, timeout=10.0)
        if r.status_code == 200:
            data = r.json()
            if isinstance(data.get("state"), dict):
                with sess.state_lock:
                    sess.state_cache["data"] = data["state"]
                    sess.state_cache["ts"] = time.monotonic()
            sess.show_toast(f"权限已切换 → {tag} {desc}")
            if not silent:
                c = sess.make_console()
                c.print(f"  [#7c85a6]权限已切换 →[/] [bold {col}]{tag}[/] [#e5e7eb]{desc}[/]  [#5b6385]·  Shift+Tab 循环切换[/]")
                sess.writer.flush()
            return
        sess.show_toast(f"权限切换失败 (HTTP {r.status_code})")
    except Exception as exc:
        sess.show_toast(f"权限切换失败: {exc}")


def resolve_approval_async(sess: Any, action: str) -> None:
    act_labels = {"allow_once": "允许一次", "always_allow": "始终允许", "deny": "已拒绝"}
    sess.pending_approval["active"] = False
    sess.invalidate()

    def _worker() -> None:
        try:
            r = sess.client.post(f"{sess.base_url}/api/tool/approve", json={"action": action}, timeout=10.0)
            ok = r.status_code == 200 and bool((r.json() or {}).get("ok"))
            if ok:
                sess.transcript.append_ansi_lines(
                    f"\033[38;2;74;222;128m  ↳ 审批操作: {act_labels.get(action, action)}\033[0m"
                )
                sess.show_toast(f"✓ 审批已执行: {act_labels.get(action, action)}")
            else:
                sess.pending_approval["active"] = True
                sess.show_toast("未找到可点击的审批按钮（可输入 /browser 查看网页）")
        except Exception as exc:
            sess.pending_approval["active"] = True
            sess.show_toast(f"审批请求失败: {exc}")
        sess.invalidate()

    threading.Thread(target=_worker, daemon=True).start()


def is_instant_local_command(raw_text: str) -> bool:
    """Commands unrelated to an active Gemini Web generation turn: execute immediately without queueing."""
    low = raw_text.strip().lower()
    if not low:
        return False
    if low in {
        "/exit", "/quit", "exit", "quit",
        "/ui", "/panel", "/companion",
        "/help", "help", "?",
        "/cls", "/clear screen",
        "/deny", "/context", "/status", "/doctor",
        "/mcp", "/lsm", "/preview", "/media",
        "/undo", "/unqueue",
    }:
        return True
    if any(
        low == cmd or low.startswith(cmd + " ")
        for cmd in (
            "/theme", "/lang", "/trace", "/browser", "/webwindow",
            "/perm", "/permissions", "/allow", "/copy", "/queue", "/undo", "/unqueue",
            "/cd", "/add-dir", "/preview", "/media",
        )
    ):
        return True
    for prefix in ("/mcp ", "/lsm "):
        if low.startswith(prefix):
            sub = low[len(prefix):].strip().split(" ", 1)[0]
            if sub in {"status", "mode", "url", "pin", "token"}:
                return True
    return False


def run_local_command_direct(sess: Any, user_in: str, *, use_dedicated_client: bool = False) -> bool:
    """Execute a local/non-web slash command. Returns True if handled."""
    console = sess.make_console()
    low = user_in.strip().lower()

    if low in {"/exit", "/quit", "exit", "quit"}:
        console.print(t("cli.exit.stopping"))
        sess.writer.flush()
        sess.should_shutdown_on_exit = True
        if sess.app is not None:
            sess.app.exit(result=0)
        return True

    if low == "/tui classic":
        sess.switch_to_classic = True
        if sess.app is not None:
            sess.app.exit(result=0)
        return True

    if low in {"/ui", "/panel", "/companion"}:
        sess.cli_mod.launch_companion_ui(console)
        sess.writer.flush()
        return True

    if low in {"/undo", "/unqueue"} or low.startswith("/undo ") or low.startswith("/unqueue "):
        parts_u = low.split()
        idx_u = int(parts_u[1]) if len(parts_u) >= 2 and parts_u[1].isdigit() else None
        sess.undo_queued_item(index=idx_u, restore_to_composer=True)
        return True

    if low == "/queue" or low.startswith("/queue "):
        arg = low.split(" ", 1)[1].strip() if " " in low else "list"
        arg_parts = arg.split()
        sub_q = arg_parts[0] if arg_parts else "list"
        is_en = get_language() == "en"
        if sub_q in {"pop", "undo", "cancel"}:
            idx_q = int(arg_parts[1]) if len(arg_parts) >= 2 and arg_parts[1].isdigit() else None
            sess.undo_queued_item(index=idx_q, restore_to_composer=True)
            return True
        if sub_q in {"del", "rm", "remove", "delete"}:
            if len(arg_parts) >= 2 and arg_parts[1].isdigit():
                sess.undo_queued_item(index=int(arg_parts[1]), restore_to_composer=True)
            else:
                console.print("[#eab308]用法: /queue del <编号>（或直接按 Alt+U 撤回最后一条）[/]")
                sess.writer.flush()
            return True
        with sess.queue_lock:
            if arg in {"clear", "reset", "empty"}:
                n = len(sess.pending_queue)
                sess.pending_queue.clear()
                msg = f"Cleared {n} queued message(s)." if is_en else f"已清空 {n} 条待发队列消息。"
                console.print(f"[#22c55e]✓ {msg}[/]")
                sess.show_toast(f"✓ {msg}")
            else:
                if not sess.pending_queue:
                    console.print("[#7c85a6]Queue is empty.[/]" if is_en else "[#7c85a6]当前待发队列为空（生成期间直接输入回车即可排队）。[/]")
                else:
                    hdr = f"Queued messages ({len(sess.pending_queue)}):" if is_en else f"当前待发队列（共 {len(sess.pending_queue)} 条）："
                    console.print(f"[bold #38bdf8]{hdr}[/]")
                    for qi, qitem in enumerate(sess.pending_queue, start=1):
                        tag = "⚡ " if qitem.get("steer") else ""
                        prev = sess.cli_mod._truncate_for_cols(str(qitem.get("display") or "").replace("\n", " "), 72)
                        console.print(f"  [bold]{qi}.[/] {tag}{prev}")
                    hint = "  Press Alt+U or use /undo, /queue del <N>, or /queue clear." if is_en else "  按 Alt+U 或输入 /undo 撤回末条（回填输入框），/queue del <编号> 删指定条，/queue clear 清空。"
                    console.print(f"[#7c85a6]{hint}[/]")
        sess.writer.flush()
        sess.invalidate()
        return True

    if low == "/theme" or low.startswith("/theme "):
        arg = low.split(" ", 1)[1].strip() if " " in low else "toggle"
        cur_t = sess.cli_mod.get_ui_theme()
        if arg in {"toggle", ""}:
            nxt_t = "light" if cur_t == "dark" else "dark"
        elif arg in {"light", "day", "bright", "白", "明亮", "浅色"}:
            nxt_t = "light"
        elif arg in {"dark", "night", "黑", "暗黑", "深色"}:
            nxt_t = "dark"
        else:
            console.print("[#7c85a6]用法: /theme [light|dark|toggle]（直接输入 /theme 在明暗之间切换）[/]")
            sess.writer.flush()
            return True
        sess.apply_theme(nxt_t, persist=True, notify=True)
        return True

    if low == "/lang" or low.startswith("/lang "):
        arg = low.split(" ", 1)[1].strip() if " " in low else ""
        avail = ", ".join(available_languages())
        if not arg:
            console.print(t("cli.lang.current", lang=get_language(), available=avail))
        elif arg in available_languages():
            sess.apply_language(arg, persist=True, notify=True)
            console.print(t("cli.lang.switched", lang=get_language()))
        else:
            console.print(t("cli.lang.unsupported", lang=arg, available=avail))
        sess.writer.flush()
        return True

    if low == "/trace" or low.startswith("/trace "):
        arg = low.split(" ", 1)[1].strip() if " " in low else ""
        if arg == "cycle":
            order = ["collapsed", "hidden", "expanded"]
            sess.trace_mode = order[(order.index(sess.trace_mode) + 1) % len(order)]
            labels = {
                "collapsed": t("cli.trace.mode_collapsed_ctrlo"),
                "hidden": t("cli.trace.mode_hidden_ctrlo"),
                "expanded": t("cli.trace.mode_expanded_ctrlo"),
            }
            console.print(labels[sess.trace_mode])
        elif arg == "on":
            sess.trace_mode = "expanded"
            console.print(t("cli.trace.switched_on"))
        elif arg in {"off", "collapse", "collapsed"}:
            sess.trace_mode = "collapsed"
            console.print(t("cli.trace.switched_off"))
        elif arg in {"hide", "none", "mute"}:
            sess.trace_mode = "hidden"
            console.print(t("cli.trace.switched_hide"))
        else:
            if sess.turn_history:
                sess.trace_overlay_idx = len(sess.turn_history) - 1
                sess.trace_overlay_open = True
            else:
                console.print(t("cli.trace.none_session"))
        sess.writer.flush()
        sess.invalidate()
        return True

    if low in {"/browser", "/webwindow"} or low.startswith("/browser "):
        arg = low.split(" ", 1)[1].strip() if " " in low else "toggle"
        if arg not in {"show", "hide", "toggle", "start", "open", "relaunch", "restart"}:
            arg = "toggle"
        if use_dedicated_client:
            with httpx.Client(trust_env=False) as c_loc:
                sess.cli_mod.toggle_browser_window(console, c_loc, sess.base_url, arg)
                st_loc = sess.cli_mod.fetch_state(c_loc, sess.base_url)
        else:
            sess.cli_mod.toggle_browser_window(console, sess.client, sess.base_url, arg)
            st_loc = sess.cli_mod.fetch_state(sess.client, sess.base_url)
        sess.writer.flush()
        with sess.state_lock:
            sess.state_cache["data"] = st_loc
            sess.state_cache["ts"] = time.monotonic()
        sess.invalidate()
        return True

    if low in {"/perm", "/permissions"} or low.startswith(("/perm ", "/permissions ")):
        arg = low.split(" ", 1)[1].strip() if " " in low else ""
        if arg in VALID_PERMISSION_MODES:
            set_permission_mode_sync(sess, arg, silent=False)
        else:
            with sess.state_lock:
                cur_p = str(((sess.state_cache.get("data") or {}).get("config") or {}).get("permission_mode") or "ask").lower()
            console.print(f"[#60a5fa]当前权限模式:[/] [bold]{cur_p}[/]  ·  可选: `readonly` (只读) | `ask` (每次询问) | `auto` (自动放行) · 也可按 [bold]Shift+Tab[/] 循环切换")
            sess.writer.flush()
        return True

    if low == "/allow" or low.startswith("/allow "):
        arg = low.split(" ", 1)[1].strip() if " " in low else ""
        resolve_approval_async(sess, "always_allow" if arg == "always" else "allow_once")
        return True

    if low == "/deny":
        resolve_approval_async(sess, "deny")
        return True

    if low == "/copy" or low.startswith("/copy "):
        return _handle_copy_command(sess, console, low)

    if low in {"/preview", "/media"} or low.startswith(("/preview ", "/media ")):
        return _handle_preview_command(sess, console, user_in.strip(), use_dedicated_client=use_dedicated_client)

    if low in {"/help", "help", "?"}:
        sess.cli_mod.print_help(console)
        sess.writer.flush()
        return True

    if low in {"/cls", "/clear screen"}:
        sess.transcript.clear()
        if use_dedicated_client:
            with httpx.Client(trust_env=False) as c_loc:
                st_loc = sess.cli_mod.fetch_state(c_loc, sess.base_url)
        else:
            st_loc = sess.cli_mod.fetch_state(sess.client, sess.base_url)
        with sess.state_lock:
            sess.state_cache["data"] = st_loc
            sess.state_cache["ts"] = time.monotonic()
        sess.emit_banner()
        return True

    if use_dedicated_client and is_instant_local_command(user_in):
        with httpx.Client(trust_env=False) as c_loc:
            handled, _ = sess.feature_router.handle_command(
                user_in=user_in,
                console=console,
                client=c_loc,
                base_url=sess.base_url,
                send_turn=lambda _p: (0, ""),
                fetch_state=lambda: sess.cli_mod.fetch_state(c_loc, sess.base_url),
            )
        sess.writer.flush()
        sess.invalidate()
        return bool(handled)

    return False


def _handle_copy_command(sess: Any, console: Any, low: str) -> bool:
    arg = low.split(" ", 1)[1].strip() if " " in low else "last"
    if arg == "code" or arg.startswith("code "):
        if not sess.code_blocks_history:
            console.print("[#eab308]当前会话还没有可复制的代码块。[/]")
            sess.writer.flush()
            return True
        sub_num = arg.split(" ", 1)[1].strip() if " " in arg else ""
        if sub_num.isdigit():
            idx = int(sub_num) - 1
            blk = sess.code_blocks_history[idx] if 0 <= idx < len(sess.code_blocks_history) else None
        else:
            blk = sess.code_blocks_history[-1]
        if not blk:
            console.print(f"[#eab308]代码块编号超出范围（当前共 {len(sess.code_blocks_history)} 个）。[/]")
            sess.writer.flush()
            return True
        if clipboard_set(blk["code"]):
            console.print(f"[#22c55e]✓ 已复制 {blk['lang']} 代码块 ({len(blk['code'].splitlines())} 行)。[/]")
            sess.show_toast(f"✓ 已复制 {blk['lang']} 代码块")
        else:
            console.print("[#ef4444]写入剪贴板失败。[/]")
        sess.writer.flush()
        return True

    if not sess.answer_history:
        console.print("[#eab308]当前会话还没有可复制的回复。[/]")
        sess.writer.flush()
        return True
    if arg == "prompt":
        target_txt, label = sess.answer_history[-1]["prompt"], "最近一次提问"
    elif arg.isdigit():
        idx = int(arg) - 1
        if 0 <= idx < len(sess.answer_history):
            target_txt, label = sess.answer_history[idx]["answer"], f"第 {arg} 轮回复"
        else:
            console.print(f"[#eab308]轮次超出范围（当前共 {len(sess.answer_history)} 轮）。[/]")
            sess.writer.flush()
            return True
    else:
        target_txt, label = sess.answer_history[-1]["answer"], "最近一条回复"

    if clipboard_set(target_txt):
        console.print(f"[#22c55e]✓ 已复制{label}到剪贴板 ({len(target_txt)} 字)。[/]")
        sess.show_toast(f"✓ 已复制{label} ({len(target_txt)} 字)")
    else:
        console.print("[#ef4444]写入剪贴板失败。[/]")
    sess.writer.flush()
    return True


def _handle_preview_command(sess: Any, console: Any, raw_in: str, *, use_dedicated_client: bool = False) -> bool:
    arg = raw_in.split(" ", 1)[1].strip() if " " in raw_in else ""
    if arg:
        cleaned = arg.strip().strip('"').strip("'")
        p = Path(cleaned).expanduser()
        if not p.is_absolute():
            p = (sess.feature_router.cwd / p).resolve()
        if not p.is_file():
            console.print(f"[#ef4444]未找到文件:[/] {p}")
            sess.writer.flush()
            return True
        kind = classify_media_kind("", p.name)
        if kind == "image":
            emit_image_preview_card(sess, {"path": str(p), "filename": p.name, "alt": p.name, "size_bytes": p.stat().st_size})
        else:
            emit_file_download_card(
                sess,
                {"path": str(p), "filename": p.name, "ext": p.suffix.lower(), "size_bytes": p.stat().st_size, "source_type": "local"},
            )
        sess.invalidate()
        return True

    try:
        if use_dedicated_client:
            with httpx.Client(trust_env=False) as c_loc:
                r = c_loc.get(f"{sess.base_url}/api/media", timeout=6.0)
        else:
            r = sess.client.get(f"{sess.base_url}/api/media", timeout=6.0)
        items = (r.json() or {}).get("items") if r.status_code == 200 else []
    except Exception as exc:
        console.print(f"[#ef4444]读取媒体列表失败:[/] {exc}")
        sess.writer.flush()
        return True

    if not items:
        console.print("[#7c85a6]暂无已生成的图片或文件（用法: /preview <本地文件路径>）。[/]")
        sess.writer.flush()
        return True

    for it in items[:3]:
        if classify_media_kind(str(it.get("mime_type") or ""), str(it.get("filename") or "")) == "image":
            emit_image_preview_card(sess, it)
        else:
            emit_file_download_card(sess, {**it, "source_type": "local"})
    sess.invalidate()
    return True
