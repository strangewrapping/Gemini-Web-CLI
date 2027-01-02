"""SSE turn streaming worker for the full-screen TUI."""

from __future__ import annotations

import codecs
import json
import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx

from bridge.i18n import get_language, t

from .code_cards import TuiMarkdownStreamer
from .media_cards import emit_file_download_card, emit_image_preview_card
from .turn_ui import (
    emit_settlement_and_hints,
    emit_tool_event,
    format_lsm_busy_detail,
    record_thought_steps,
    render_thought_milestone_lines,
    start_lsm_status_watcher,
)


def stream_turn(sess: Any, prompt_text: str) -> Tuple[int, str]:
    """Send a prompt over Gemini v1beta SSE and stream thoughts, tools, and Markdown."""
    console = sess.make_console()
    prepared = sess.feature_router.preprocess_prompt(prompt_text, console)
    sess.writer.flush()

    url = f"{sess.base_url}/v1beta/models/gemini-web:streamGenerateContent?alt=sse"
    headers = {
        "x-goog-api-key": sess.token,
        "Content-Type": "application/json",
        "X-GWB-CWD": str(getattr(sess.feature_router, "cwd", "") or ""),
    }
    payload = {"contents": [{"role": "user", "parts": [{"text": prepared}]}]}

    expand_thoughts = sess.trace_mode == "expanded"
    hide_thoughts = sess.trace_mode == "hidden"
    streamer = TuiMarkdownStreamer(
        sess.transcript,
        sess.cli_mod,
        on_copy_code=lambda lang, code: sess.show_toast(
            f"✓ 已复制 {lang} 代码块 ({len(code.splitlines())} 行 / {len(code)} 字)"
        ),
        code_blocks_store=sess.code_blocks_history,
    )
    thought_buf = ""
    thought_steps: List[str] = []
    last_milestone_lines: List[str] = []
    thought_block_seq = 0
    thought_block_id = f"thought_{int(time.time() * 1000)}_{thought_block_seq}"
    emitted_tool_keys: set[str] = set()
    thought_started: Optional[float] = None
    thought_elapsed = 0
    in_expanded_thought = False
    has_answer = False
    has_output = False
    answer_chunks: List[str] = []
    last_usage_meta: Optional[Dict[str, Any]] = None
    bridge_error: Optional[Dict[str, Any]] = None
    chip_fallback_used = False
    rendered_image_urls: set[str] = set()
    sess.pending_approval["active"] = False

    with sess.busy_lock:
        sess.busy_state["phase"] = "Thinking"
        sess.busy_state["detail"] = ""
        sess.busy_state["last_thought"] = ""
        sess.busy_state["lsm_calls"] = 0
        sess.busy_state["started_at"] = time.monotonic()
        sess.busy_state["stream_client"] = None
        sess.busy_state["stream_resp"] = None
        abort_ev: threading.Event = sess.busy_state["abort"]
        abort_ev.clear()
    sess.invalidate()

    started_at = time.monotonic()
    lsm_stop = threading.Event()
    start_lsm_status_watcher(sess, lsm_stop)

    try:
        with httpx.Client(trust_env=False) as stream_client:
            with sess.busy_lock:
                sess.busy_state["stream_client"] = stream_client
            with stream_client.stream("POST", url, headers=headers, json=payload, timeout=None) as resp:
                with sess.busy_lock:
                    sess.busy_state["stream_resp"] = resp
                if resp.status_code != 200:
                    err_body = resp.read().decode("utf-8", errors="replace")
                    console.print(f"[bold #ef4444]HTTP {resp.status_code}:[/] {err_body}")
                    sess.writer.flush()
                    return 1, ""

                buf = ""
                decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
                for chunk_bytes in resp.iter_bytes():
                    if abort_ev.is_set():
                        streamer.flush()
                        abort_done_ev = sess.busy_state.get("abort_done")
                        if abort_done_ev is not None and not abort_done_ev.is_set():
                            abort_done_ev.wait(timeout=11.0)
                        else:
                            try:
                                stream_client.post(f"{sess.base_url}/api/turn/stop", timeout=10.0)
                            except Exception:
                                pass
                        with sess.busy_lock:
                            is_steering = bool(sess.busy_state.get("steering"))
                        if not is_steering:
                            console.print(t("cli.stream.aborted"))
                            sess.writer.flush()
                        return 130, "".join(answer_chunks)
                    if not chunk_bytes:
                        continue
                    buf += decoder.decode(chunk_bytes, final=False)
                    while "\n" in buf:
                        line, buf = buf.split("\n", 1)
                        line = line.strip()
                        if not line or not line.startswith("data: "):
                            continue
                        try:
                            frame = json.loads(line[6:])
                        except Exception:
                            continue

                        if isinstance(frame.get("usageMetadata"), dict):
                            last_usage_meta = frame["usageMetadata"]
                        if isinstance(frame.get("bridgeError"), dict):
                            bridge_error = frame["bridgeError"]

                        b_ev = frame.get("bridgeEvent")
                        if isinstance(b_ev, dict) and b_ev.get("type") == "MEDIA_OUTPUT":
                            has_output = True
                            streamer.flush()
                            for m_item in b_ev.get("items") or []:
                                if isinstance(m_item, dict):
                                    emit_image_preview_card(sess, m_item)
                                    if m_item.get("file_url"):
                                        rendered_image_urls.add(str(m_item["file_url"]))
                            sess.invalidate()
                            continue
                        if isinstance(b_ev, dict) and b_ev.get("type") == "FILE_OUTPUT":
                            has_output = True
                            streamer.flush()
                            for f_item in b_ev.get("items") or []:
                                if isinstance(f_item, dict):
                                    emit_file_download_card(sess, f_item)
                            sess.invalidate()
                            continue
                        if isinstance(b_ev, dict) and b_ev.get("type") == "TOOL_EVENT":
                            has_output = True
                            emit_tool_event(sess, b_ev, started_at, emitted_tool_keys)
                            continue
                        if isinstance(b_ev, dict) and b_ev.get("type") == "AUTO_VISION":
                            has_output = True
                            streamer.flush()
                            v_st = str(b_ev.get("status") or "")
                            v_hop = int(b_ev.get("hop") or 0)
                            v_max = int(b_ev.get("max_hops") or 3)
                            v_int = bool(b_ev.get("interrupted"))
                            v_att = [str(x) for x in (b_ev.get("attached") or []) if str(x)]
                            v_err = [str(x) for x in (b_ev.get("errors") or []) if str(x)]
                            v_skip = [str(x) for x in (b_ev.get("skipped") or []) if str(x)]
                            is_lt = sess.cli_mod.get_ui_theme() == "light"
                            c_c = "38;2;37;99;235" if is_lt else "38;2;56;189;248"
                            w_c = "38;2;180;83;9" if is_lt else "38;2;251;191;36"
                            m_c = "38;2;82;82;91" if is_lt else "38;2;148;163;184"
                            if v_st == "continuing":
                                has_answer = False
                                thought_buf = ""
                                thought_steps = []
                                last_milestone_lines = []
                                thought_block_seq += 1
                                thought_block_id = f"thought_{int(time.time() * 1000)}_{thought_block_seq}"
                                in_expanded_thought = False
                                thought_started = None
                                mode_lbl = "已自动中断并上传" if v_int else "已自动上传"
                                files_lbl = "、".join(v_att[:4]) + (f" 等 {len(v_att)} 张" if len(v_att) > 4 else "")
                                sess.transcript.append_ansi_lines("")
                                if v_att:
                                    sess.transcript.append_ansi_lines(
                                        f"  \033[1;{c_c}m◎  自动看图 ({v_hop}/{v_max})\033[0m "
                                        f"\033[{m_c}m{mode_lbl} {files_lbl}，继续会话…\033[0m"
                                    )
                                else:
                                    sess.transcript.append_ansi_lines(
                                        f"  \033[1;{w_c}m◎  自动看图 ({v_hop}/{v_max})\033[0m "
                                        f"\033[{m_c}m图片加载失败，已回传路径提示让模型修正…\033[0m"
                                    )
                                if v_err:
                                    sess.transcript.append_ansi_lines(
                                        f"    \033[{w_c}m· 跳过/失败: {'; '.join(v_err[:2])}\033[0m"
                                    )
                                if v_skip:
                                    sess.transcript.append_ansi_lines(
                                        f"    \033[{m_c}m· 未改动重复图已跳过: {', '.join(v_skip[:2])}\033[0m"
                                    )
                                with sess.busy_lock:
                                    sess.busy_state["phase"] = "Thinking"
                                    sess.busy_state["detail"] = f"自动看图 {v_hop}/{v_max}: {v_att[0]}" if v_att else f"自动看图 {v_hop}/{v_max}"
                                    sess.busy_state["last_thought"] = ""
                                    sess.busy_state["started_at"] = time.monotonic()
                            elif v_st == "hop_limit":
                                sess.transcript.append_ansi_lines(
                                    f"  \033[1;{w_c}m◎  自动看图已达上限 ({v_hop}/{v_max})\033[0m "
                                    f"\033[{m_c}m可用 /vision hops <1-8> 调高上限，或直接回复继续。\033[0m"
                                )
                            elif v_st == "all_duplicates":
                                sess.transcript.append_ansi_lines(
                                    f"  \033[1;{m_c}m◎  自动看图跳过\033[0m "
                                    f"\033[{m_c}m请求的图片未发生变化且本轮已查看，避免重复上传。\033[0m"
                                )
                            elif v_st == "error_limit":
                                sess.transcript.append_ansi_lines(
                                    f"  \033[1;{w_c}m◎  自动看图终止\033[0m "
                                    f"\033[{m_c}m连续无法读取目标图片 ({'; '.join(v_err[:2])})。\033[0m"
                                )
                            sess.invalidate()
                            continue
                        if isinstance(b_ev, dict) and b_ev.get("type") == "TURN_STAGE":
                            stg = str(b_ev.get("stage") or "")
                            w_c = "38;2;180;83;9" if sess.cli_mod.get_ui_theme() == "light" else "38;2;251;191;36"
                            c_c = "38;2;37;99;235" if sess.cli_mod.get_ui_theme() == "light" else "38;2;56;189;248"
                            m_c = "38;2;82;82;91" if sess.cli_mod.get_ui_theme() == "light" else "38;2;148;163;184"
                            if stg == "chip_fallback":
                                chip_fallback_used = True
                                sess.transcript.append_ansi_lines(
                                    f"  \033[1;{w_c}m⚠  MCP 芯片未弹出\033[0m \033[{m_c}m已降级为纯文本前缀（首次冷加载较慢，如未触发工具请重发一次）\033[0m"
                                )
                                sess.invalidate()
                                continue
                            if stg == "mcp_auto_wake":
                                rsn_map = {
                                    "lsm_restarted": "LSM 刚重启",
                                    "idle_timeout": "闲置超时",
                                    "after_disconnect": "上轮断开",
                                    "new_conversation": "新对话首轮",
                                    "handoff_new_chat": "交接新会话",
                                    "handoff_reattach": "交接自动续挂",
                                    "session_cold": "首轮建连",
                                }
                                rsn_lbl = rsn_map.get(str(b_ev.get("detail") or ""), "待唤醒")
                                sess.transcript.append_ansi_lines(
                                    f"  \033[1;{c_c}m⚡  MCP 智能唤醒\033[0m \033[{m_c}m（{rsn_lbl}，本轮自动挂载 @Local Shell Mcp，热连后将直接秒发）\033[0m"
                                )
                                sess.invalidate()
                                continue
                            if stg == "mcp_auth_expired":
                                streamer.flush()
                                e_c = "38;2;225;29;72" if sess.cli_mod.get_ui_theme() == "light" else "38;2;251;113;133"
                                sess.transcript.append_ansi_lines("")
                                sess.transcript.append_ansi_lines(
                                    f"  \033[1;{e_c}m⚠  MCP 鉴权失效 (401 Unauthorized)\033[0m \033[{m_c}m请执行 /browser show 到 Gemini 网页的 Local Shell Mcp 点一次重新授权（PIN 可用 /mcp pin 复制），已跳过无效重试。\033[0m"
                                )
                                sess.invalidate()
                                continue
                            if stg == "mcp_auto_retry":
                                streamer.flush()
                                has_answer = False
                                thought_buf = ""
                                thought_steps = []
                                last_milestone_lines = []
                                thought_block_seq += 1
                                thought_block_id = f"thought_{int(time.time() * 1000)}_{thought_block_seq}"
                                answer_chunks.clear()
                                sess.transcript.append_ansi_lines("")
                                sess.transcript.append_ansi_lines(
                                    f"  \033[1;{w_c}m↻  MCP 会话已断开\033[0m \033[{m_c}m正在自动补挂 @Local Shell Mcp 重连并重试本轮…\033[0m"
                                )
                                with sess.busy_lock:
                                    sess.busy_state["phase"] = "Reconnecting"
                                    sess.busy_state["detail"] = "Local Shell Mcp"
                                    sess.busy_state["last_thought"] = ""
                                    sess.busy_state["lsm_calls"] = 0
                                    sess.busy_state["started_at"] = time.monotonic()
                                sess.invalidate()
                                continue

                        for cand in frame.get("candidates") or []:
                            for part in (cand.get("content") or {}).get("parts") or []:
                                txt = part.get("text")
                                if not txt:
                                    continue
                                has_output = True
                                if part.get("thought"):
                                    if thought_started is None:
                                        thought_started = time.monotonic()
                                    thought_buf += txt
                                    thought_steps = record_thought_steps(thought_buf)
                                    latest = thought_steps[-1] if thought_steps else ""
                                    with sess.busy_lock:
                                        sess.busy_state["last_thought"] = latest
                                        lsm_n = int(sess.busy_state.get("lsm_calls") or 0)
                                        if lsm_n > 0:
                                            sess.busy_state["phase"] = "Tool"
                                            sess.busy_state["detail"] = format_lsm_busy_detail(lsm_n, latest)
                                        else:
                                            sess.busy_state["phase"] = "Thinking"
                                            sess.busy_state["detail"] = latest
                                    if not hide_thoughts:
                                        if expand_thoughts:
                                            if not in_expanded_thought:
                                                th_hdr = "Thinking" if get_language() == "en" else "思考过程"
                                                sess.transcript.append_ansi_lines(f"\033[1;38;2;34;211;238m✦\033[0m \033[1;38;2;192;132;252m{th_hdr}\033[0m")
                                                in_expanded_thought = True
                                            for tln in txt.splitlines():
                                                if tln.strip():
                                                    sess.transcript.append_ansi_lines(f"\033[38;2;124;58;237m  │ \033[38;2;165;180;252m{tln}\033[0m")
                                        else:
                                            m_lines = render_thought_milestone_lines(
                                                thought_steps,
                                                is_light=(sess.cli_mod.get_ui_theme() == "light"),
                                                is_en=(get_language() == "en"),
                                                truncate_fn=sess.cli_mod._truncate_for_cols,
                                                max_visible=12,
                                            )
                                            if m_lines and m_lines != last_milestone_lines:
                                                last_milestone_lines = m_lines
                                                sess.transcript.upsert_block(thought_block_id, m_lines)
                                    sess.invalidate()
                                else:
                                    if not has_answer:
                                        if thought_started is not None:
                                            thought_elapsed = max(1, int(time.monotonic() - thought_started))
                                        if thought_steps and not expand_thoughts and not hide_thoughts:
                                            th_sum = (
                                                f"Thought for {thought_elapsed}s · {len(thought_steps)} steps "
                                                if get_language() == "en"
                                                else f"已思考 {thought_elapsed} 秒 · {len(thought_steps)} 步 "
                                            )
                                            sess.transcript.append_ansi_lines(
                                                f"\033[38;2;244;114;182m✦\033[0m \033[38;2;148;163;184m"
                                                f"{th_sum}"
                                                f"({t('cli.trace.hint_expand')})\033[0m\n"
                                            )
                                        elif in_expanded_thought:
                                            sess.transcript.append_ansi_lines("")
                                        has_answer = True
                                        with sess.busy_lock:
                                            sess.busy_state["phase"] = "Generating"
                                            sess.busy_state["detail"] = ""
                                        sess.invalidate()
                                    answer_chunks.append(txt)
                                    display_txt = txt
                                    if rendered_image_urls and "[Generated Image " in display_txt:
                                        kept_lns = [
                                            ln for ln in display_txt.splitlines(keepends=True)
                                            if not any(u in ln for u in rendered_image_urls)
                                        ]
                                        display_txt = "".join(kept_lns)
                                        if not display_txt.strip():
                                            continue
                                    if len(display_txt) <= 8 or streamer.is_inside_collapsed_code():
                                        streamer.feed(display_txt)
                                    else:
                                        t_len = len(display_txt)
                                        step, delay = (3, 0.018) if t_len <= 90 else ((6, 0.016) if t_len <= 280 else (14, 0.014))
                                        pos_p = 0
                                        while pos_p < t_len:
                                            if abort_ev.is_set():
                                                break
                                            if streamer.is_inside_collapsed_code():
                                                streamer.feed(display_txt[pos_p:])
                                                break
                                            end_p = min(t_len, pos_p + step)
                                            streamer.feed(display_txt[pos_p:end_p])
                                            pos_p = end_p
                                            if pos_p < t_len:
                                                time.sleep(delay)
                buf += decoder.decode(b"", final=True)

        streamer.flush()
        if not has_answer and thought_steps and not expand_thoughts and not hide_thoughts:
            thought_elapsed = max(1, int(time.monotonic() - (thought_started or started_at)))
            th_sum = (
                f"Thought for {thought_elapsed}s · {len(thought_steps)} steps "
                if get_language() == "en"
                else f"已思考 {thought_elapsed} 秒 · {len(thought_steps)} 步 "
            )
            sess.transcript.append_ansi_lines(
                f"\033[38;2;244;114;182m✦\033[0m \033[38;2;148;163;184m"
                f"{th_sum}"
                f"({t('cli.trace.hint_expand')})\033[0m"
            )
        if not has_output:
            empty_lbl = "(empty response)" if get_language() == "en" else "（空回复）"
            sess.transcript.append_ansi_lines(f"\033[38;2;100;116;139m{empty_lbl}\033[0m")

        ans_md = "".join(answer_chunks)
        emit_settlement_and_hints(
            sess,
            prepared,
            ans_md,
            max(0.1, time.monotonic() - started_at),
            last_usage_meta,
            had_error=bool(bridge_error or not has_output),
            chip_fallback=chip_fallback_used,
        )
        if ans_md.strip():
            sess.answer_history.append({"prompt": prompt_text, "answer": ans_md.strip()})
        if thought_steps:
            sess.turn_history.append(
                {
                    "turn_no": len(sess.turn_history) + 1,
                    "prompt": prepared,
                    "steps": list(thought_steps),
                    "elapsed_s": thought_elapsed or max(1, int(time.monotonic() - started_at)),
                }
            )
        return 0, ans_md
    except Exception as exc:
        streamer.flush()
        if abort_ev.is_set():
            with sess.busy_lock:
                is_steering = bool(sess.busy_state.get("steering"))
            if not is_steering:
                console.print(t("cli.stream.aborted"))
                sess.writer.flush()
            return 130, "".join(answer_chunks)
        err_txt = str(exc)
        is_drop = isinstance(exc, (ConnectionResetError, httpx.RemoteProtocolError, httpx.ReadError, httpx.ConnectError)) or "10054" in err_txt
        if is_drop:
            if get_language() == "en":
                console.print(f"\n[bold #ef4444]Local bridge disconnected:[/] {err_txt}")
                console.print("[#94a3b8]  (Bridge daemon may have exited/restarted; run /browser start if needed and /resume 1 to rejoin.)[/]")
            else:
                console.print(f"\n[bold #ef4444]本地桥接连接已断开:[/] {err_txt}")
                console.print("[#94a3b8]  （后台桥接服务可能已重启或退出；若任务在网页端仍在运行，恢复后可用 /resume 1 接回。）[/]")
        else:
            console.print(f"\n[bold #ef4444]Bridge connection error:[/] {err_txt}")
        sess.writer.flush()
        return 1, ""
    finally:
        lsm_stop.set()
        sess.pending_approval["active"] = False
        with sess.busy_lock:
            sess.busy_state["stream_resp"] = None
            sess.busy_state["stream_client"] = None
        with sess.state_lock:
            sess.state_cache["data"] = sess.cli_mod.fetch_state(sess.client, sess.base_url)
            sess.state_cache["ts"] = time.monotonic()
