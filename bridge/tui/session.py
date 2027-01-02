"""Runtime state container and turn/queue/steer coordinator for the full-screen TUI."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
from prompt_toolkit.application import Application
from prompt_toolkit.buffer import Buffer
from rich.console import Console

from bridge.features import FeatureRouter
from bridge.i18n import get_language, set_language

from .clipboard import PasteManager, clipboard_set
from .commands import is_instant_local_command, run_local_command_direct
from .stream_worker import stream_turn
from .transcript import TranscriptControl, TranscriptStreamWriter


class TuiSession:
    """Owns shared runtime state, queue/steer dispatch, and theme/language coordination."""

    def __init__(self, cli_mod: Any, client: httpx.Client, base_url: str, token: str) -> None:
        self.cli_mod = cli_mod
        self.client = client
        self.base_url = base_url
        self.token = token

        self.state_lock = threading.Lock()
        self.state_cache: Dict[str, Any] = {"data": cli_mod.fetch_state(client, base_url), "ts": time.monotonic()}
        self.mcp_status: Dict[str, Any] = {}
        cfg = (self.state_cache["data"] or {}).get("config") if isinstance(self.state_cache["data"], dict) else None
        if cfg:
            set_language(get_language(cfg))
            init_theme = str(((cfg.get("ui") or {}) if isinstance(cfg.get("ui"), dict) else {}).get("theme") or "dark").lower()
            cli_mod.set_ui_theme(init_theme)
        cli_mod.apply_terminal_osc_theme()

        self.turn_history: List[Dict[str, Any]] = []
        self.answer_history: List[Dict[str, str]] = []
        self.code_blocks_history: List[Dict[str, str]] = []
        self.trace_mode = "collapsed"
        self.trace_overlay_open = False
        self.trace_overlay_idx = 0
        self.switch_to_classic = False
        self.should_shutdown_on_exit = False
        self.toast_state: Dict[str, Any] = {"text": "", "until": 0.0}
        self.pending_approval: Dict[str, Any] = {
            "active": False, "toolName": "", "appName": "", "detail": "", "selected_idx": 0,
        }

        self.busy_lock = threading.Lock()
        abort_done_ev = threading.Event()
        abort_done_ev.set()
        self.busy_state: Dict[str, Any] = {
            "busy": False,
            "phase": "",
            "detail": "",
            "started_at": 0.0,
            "abort": threading.Event(),
            "abort_done": abort_done_ev,
            "steering": False,
            "stream_client": None,
            "stream_resp": None,
        }
        self.queue_lock = threading.Lock()
        self.pending_queue: List[Dict[str, Any]] = []
        self.ctrl_c_last_ts = 0.0
        self.abort_confirm_until = 0.0
        self.announced_resume_ts = 0.0
        self.cached_resume_card_shown = False
        self.app: Optional[Application] = None
        self.input_buffer: Optional[Buffer] = None

        self.paste = PasteManager(
            client=client,
            base_url=base_url,
            project_root=cli_mod.PROJECT_ROOT,
            show_toast=self.show_toast,
            invalidate=self.invalidate,
        )
        self.transcript = TranscriptControl(
            on_change=self.invalidate,
            on_copy=self._on_drag_copy,
            on_right_click=lambda: self.paste.paste_into_composer(self.input_buffer),
        )
        pal0 = cli_mod.theme_colors()
        self.transcript._sel_style = f"bg:{pal0['sel_bg']} {pal0['sel_fg']}"
        self.writer = TranscriptStreamWriter(self.transcript)

        reserved_cmds = tuple(c.split(" ", 1)[0] for c, _ in cli_mod.get_slash_commands()) + (
            "/tui", "/allow", "/deny", "/handoff", "/new", "/perm", "/checkpoint",
            "/history", "/effort", "/cost", "/doctor", "/add-dir",
        )
        self.feature_router = FeatureRouter(
            project_root=cli_mod.PROJECT_ROOT,
            cwd=Path.cwd(),
            reserved_commands=reserved_cmds,
        )
        self.slash_completer = cli_mod.SlashCompleter(
            extra_provider=self._extra_slash,
            state_provider=self.get_cached_state,
        )

    def invalidate(self) -> None:
        if self.app is not None:
            try:
                self.app.invalidate()
            except Exception:
                pass

    def show_toast(self, msg: str, duration_s: float = 2.6) -> None:
        self.toast_state["text"] = msg
        self.toast_state["until"] = time.monotonic() + duration_s
        self.invalidate()

    def _on_drag_copy(self, selected: str) -> None:
        if clipboard_set(selected):
            self.show_toast(f"✓ 已自动复制 {len(selected)} 字到剪贴板")
        else:
            self.show_toast("复制失败（请按住 Shift 拖选或用 /copy）")

    def is_busy(self) -> bool:
        with self.busy_lock:
            return bool(self.busy_state["busy"])

    def get_cached_state(self) -> Optional[Dict[str, Any]]:
        with self.state_lock:
            return self.state_cache.get("data")

    def make_console(self) -> Console:
        w = max(48, self.transcript.last_width - 1)
        return Console(file=self.writer, force_terminal=True, color_system="truecolor", width=w, legacy_windows=False)

    def emit_banner(self) -> None:
        c = self.make_console()
        st = self.get_cached_state()
        sess = (st or {}).get("session") if isinstance(st, dict) else {}
        resumed = (sess or {}).get("last_resumed_session")
        last_s = (sess or {}).get("last_session")
        if isinstance(resumed, dict) and resumed.get("ok") and resumed.get("ts"):
            self.announced_resume_ts = float(resumed.get("ts") or 0.0)
            self.cached_resume_card_shown = False
        elif isinstance(last_s, dict) and isinstance(last_s.get("preview"), list) and last_s.get("preview"):
            self.cached_resume_card_shown = True
        self.cli_mod.print_banner(c, self.base_url, st)
        self.writer.flush()

    def _extra_slash(self) -> List[Tuple[str, str]]:
        extra = list(self.feature_router.extra_slash_entries())
        is_en = get_language() == "en"
        extra.extend([
            ("/steer", "Interrupt current turn & immediately send correction (or Alt+S)" if is_en else "生成中一键打断并立即插话改向（也可按 Alt+S）"),
            ("/queue", "View or clear queued follow-up messages" if is_en else "查看/撤销/清空生成期间的排队消息"),
            ("/tui classic", "Switch back to classic PromptSession mode" if is_en else "切回经典终端模式 (PromptSession)"),
        ])
        return extra

    def apply_language(self, next_lang: str, *, persist: bool = True, notify: bool = True) -> None:
        new_l = set_language(next_lang)
        if persist:
            try:
                r = self.client.post(f"{self.base_url}/api/config", json={"ui": {"language": new_l}}, timeout=6.0)
                if r.status_code == 200:
                    with self.state_lock:
                        self.state_cache["data"] = r.json()
                        self.state_cache["ts"] = time.monotonic()
            except Exception:
                pass
        if not self.answer_history and not self.is_busy():
            self.transcript.clear()
            self.emit_banner()
        if notify:
            self.show_toast("✓ Switched UI to English" if new_l == "en" else "✓ 终端界面已切换为简体中文")
        self.invalidate()

    def apply_theme(self, next_theme: str, *, persist: bool = True, notify: bool = True) -> None:
        t_val = self.cli_mod.set_ui_theme(next_theme)
        pal = self.cli_mod.theme_colors(t_val)
        self.transcript._sel_style = f"bg:{pal['sel_bg']} {pal['sel_fg']}"
        self.cli_mod.apply_terminal_osc_theme(t_val)
        if persist:
            try:
                r = self.client.post(f"{self.base_url}/api/config", json={"ui": {"theme": t_val}}, timeout=6.0)
                if r.status_code == 200:
                    with self.state_lock:
                        self.state_cache["data"] = r.json()
                        self.state_cache["ts"] = time.monotonic()
            except Exception:
                pass
        if not self.answer_history and not self.is_busy():
            self.transcript.clear()
            self.emit_banner()
        else:
            self.transcript.retheme(t_val)
        if notify:
            self.show_toast("✓ 已切换至 明亮模式 (暖纸白)" if t_val == "light" else "✓ 已切换至 暗黑模式 (霓虹硬边)")
        self.invalidate()

    def trigger_instant_abort(self) -> None:
        with self.busy_lock:
            if not self.busy_state["busy"]:
                return
            already = self.busy_state["abort"].is_set()
            self.busy_state["abort"].set()
            abort_done = self.busy_state["abort_done"]
            if not already:
                abort_done.clear()
            active_resp = self.busy_state.get("stream_resp")
            active_client = self.busy_state.get("stream_client")
        self.invalidate()
        if already:
            return

        def _stopper() -> None:
            try:
                for obj in (active_resp, active_client):
                    if obj is not None:
                        try:
                            obj.close()
                        except Exception:
                            pass
                try:
                    with httpx.Client(trust_env=False) as c:
                        c.post(f"{self.base_url}/api/turn/stop", timeout=11.0)
                except Exception:
                    pass
            finally:
                abort_done.set()

        threading.Thread(target=_stopper, daemon=True).start()

    def request_double_tap_abort(self) -> None:
        now = time.monotonic()
        if now <= self.abort_confirm_until:
            self.abort_confirm_until = 0.0
            self.trigger_instant_abort()
            return
        self.abort_confirm_until = now + 1.8
        self.show_toast("⚠ 1.8s 内再按一次 Esc / Ctrl+C 确认打断任务", duration_s=1.8)

    def _announce_and_abort_for_steer(self, display_text: str, *, from_queue: bool = False) -> None:
        is_en = get_language() == "en"
        preview = self.cli_mod._truncate_for_cols(display_text.replace("\n", " "), 76)
        is_lt = self.cli_mod.get_ui_theme() == "light"
        c_hi = "1;38;2;190;24;93" if is_lt else "1;38;2;244;114;182"
        c_txt = "38;2;63;63;70" if is_lt else "38;2;226;232;240"
        if from_queue:
            lbl = "Steer queued · interrupting & sending now:" if is_en else "排队转插话 · 正在打断当前生成并立即发送:"
        else:
            lbl = "Steer · interrupting & redirecting:" if is_en else "插话改向 · 正在打断当前生成并发送:"
        self.transcript.append_ansi_lines(f"\033[{c_hi}m  ⚡  {lbl}\033[0m \033[{c_txt}m{preview}\033[0m")
        self.show_toast("⚡  Interrupting to steer…" if is_en else "⚡  正在打断当前回复并插话…")
        self.trigger_instant_abort()

    def promote_queued_to_steer(self) -> bool:
        """Promote the first queued message to immediate steer while busy."""
        if not self.is_busy():
            return False
        with self.queue_lock:
            if not self.pending_queue:
                return False
            first = self.pending_queue[0]
            first["steer"] = True
            disp = str(first.get("display") or "")
        with self.busy_lock:
            self.busy_state["steering"] = True
        self._announce_and_abort_for_steer(disp, from_queue=True)
        return True

    def _enqueue_or_steer(self, display_text: str, expanded_text: str, *, steer: bool) -> None:
        if steer:
            with self.queue_lock:
                self.pending_queue.insert(0, {"display": display_text, "expanded": expanded_text, "steer": True})
            with self.busy_lock:
                self.busy_state["steering"] = True
            self._announce_and_abort_for_steer(display_text, from_queue=False)
            return

        is_en = get_language() == "en"
        preview = self.cli_mod._truncate_for_cols(display_text.replace("\n", " "), 76)
        is_lt = self.cli_mod.get_ui_theme() == "light"
        with self.queue_lock:
            self.pending_queue.append({"display": display_text, "expanded": expanded_text, "steer": False})
            q_pos = len(self.pending_queue)
        c_hi = "1;38;2;37;99;235" if is_lt else "1;38;2;56;189;248"
        c_txt = "38;2;82;82;91" if is_lt else "38;2;148;163;184"
        lbl = f"Queued (#{q_pos} · sends after turn · Alt+U undo):" if is_en else f"已加入待发队列 (#{q_pos} · 本轮结束后自动发送 · Alt+U 撤回):"
        self.transcript.append_ansi_lines(f"\033[{c_hi}m  ↳ {lbl}\033[0m \033[{c_txt}m{preview}\033[0m")
        self.show_toast(
            f"Queued #{q_pos} (Alt+U undo · Alt+S steer)" if is_en else f"已排队 #{q_pos}（Alt+U 撤回 · Alt+S 立刻插话）",
            duration_s=3.0,
        )

    def undo_queued_item(self, *, index: Optional[int] = None, restore_to_composer: bool = True) -> Optional[Dict[str, Any]]:
        """Remove a queued message (last by default, or 1-based index) and optionally restore it to composer."""
        is_en = get_language() == "en"
        with self.queue_lock:
            if not self.pending_queue:
                self.show_toast("Queue is empty" if is_en else "当前待发队列为空")
                return None
            if index is None:
                dropped = self.pending_queue.pop()
            else:
                if index < 1 or index > len(self.pending_queue):
                    self.show_toast(
                        f"Queue index #{index} out of range (1..{len(self.pending_queue)})"
                        if is_en
                        else f"排队编号 #{index} 超出范围（当前共 {len(self.pending_queue)} 条）"
                    )
                    return None
                dropped = self.pending_queue.pop(index - 1)
            remain = len(self.pending_queue)

        disp = str(dropped.get("display") or "")
        restored = False
        if restore_to_composer and disp and self.input_buffer is not None and not self.input_buffer.text.strip():
            self.input_buffer.text = disp
            self.input_buffer.cursor_position = len(disp)
            restored = True

        prev = self.cli_mod._truncate_for_cols(disp.replace("\n", " "), 56)
        is_lt = self.cli_mod.get_ui_theme() == "light"
        c_warn = "1;38;2;180;83;9" if is_lt else "1;38;2;251;191;36"
        c_txt = "38;2;82;82;91" if is_lt else "38;2;148;163;184"
        if is_en:
            suffix = " (restored to input)" if restored else ""
            lbl = f"Dequeued{suffix} (remaining {remain}):"
        else:
            suffix = "（已回填到输入框）" if restored else ""
            lbl = f"已撤回排队消息{suffix}（剩余 {remain} 条）:"
        self.transcript.append_ansi_lines(f"\033[{c_warn}m  ↩ {lbl}\033[0m \033[{c_txt}m{prev}\033[0m")
        self.show_toast(
            f"↩ Dequeued{suffix}: {prev}" if is_en else f"↩ 已撤回排队{suffix}: {prev}",
            duration_s=3.0,
        )
        self.invalidate()
        return dropped

    def submit(self, display_text: str, expanded_text: Optional[str] = None, *, force_steer: bool = False) -> None:
        cleaned_disp = display_text.strip()
        cleaned_send = (expanded_text if expanded_text is not None else display_text).strip()
        if not cleaned_disp and not cleaned_send:
            return

        low_s = cleaned_send.lower()
        if low_s == "/steer" or low_s.startswith("/steer "):
            steer_body = cleaned_send[6:].strip()
            steer_disp = cleaned_disp[6:].strip() if cleaned_disp.lower().startswith("/steer") else steer_body
            if not steer_body:
                if not self.promote_queued_to_steer():
                    self.show_toast("用法: /steer <纠偏内容>（或排队后直接按 Alt+S / 输入 /steer）")
                return
            cleaned_send, cleaned_disp, force_steer = steer_body, (steer_disp or steer_body), True

        if self.is_busy():
            if not force_steer and is_instant_local_command(cleaned_send):
                threading.Thread(
                    target=run_local_command_direct,
                    args=(self, cleaned_send),
                    kwargs={"use_dedicated_client": True},
                    daemon=True,
                ).start()
                return
            self._enqueue_or_steer(cleaned_disp, cleaned_send, steer=force_steer)
            return

        with self.busy_lock:
            if self.busy_state["busy"]:
                self._enqueue_or_steer(cleaned_disp, cleaned_send, steer=force_steer)
                return
            self.busy_state["busy"] = True
            self.busy_state["phase"] = "Working"
            self.busy_state["detail"] = ""
            self.busy_state["started_at"] = time.monotonic()
            self.busy_state["steering"] = False
            self.busy_state["abort"].clear()

        self.transcript.scroll_to_bottom()
        if self.cli_mod.get_ui_theme() == "light":
            hl_bg, hl_full_bg = "\033[48;2;254;240;138m", "bg:#fef08a"
            hl_bar, hl_prompt = "\033[38;2;255;46;136m", "\033[1;38;2;219;39;119m"
            hl_fg1, hl_fg2 = "\033[1;38;2;17;24;39m", "\033[38;2;39;39;42m"
        else:
            hl_bg, hl_full_bg = "\033[48;2;36;31;74m", "bg:#241f4a"
            hl_bar, hl_prompt = "\033[38;2;244;114;182m", "\033[1;38;2;244;114;182m"
            hl_fg1, hl_fg2 = "\033[1;38;2;248;250;252m", "\033[38;2;226;232;240m"

        user_lines = cleaned_disp.splitlines() or [""]
        echo_lines = [
            f"{hl_bg}{hl_bar}▎ {hl_prompt}❯ {hl_fg1}{u_ln}\033[0m"
            if i == 0
            else f"{hl_bg}{hl_bar}▎   {hl_fg2}{u_ln}\033[0m"
            for i, u_ln in enumerate(user_lines)
        ]
        self.transcript.append_ansi_lines("\n".join(echo_lines), full_bg=hl_full_bg)
        self.transcript.append_ansi_lines("")
        self.invalidate()
        threading.Thread(target=self.run_input_worker, args=(cleaned_send,), daemon=True).start()

    def run_input_worker(self, user_in: str) -> None:
        console = self.make_console()
        was_aborted = False
        was_steering = False
        try:
            if run_local_command_direct(self, user_in, use_dedicated_client=False):
                return

            if user_in.strip().lower() == "/clear":
                self.transcript.clear()
                self.answer_history.clear()
                self.feature_router.reset_session_memory_flag()
                new_ok = False
                try:
                    r_new = self.client.post(f"{self.base_url}/api/session/new", json={}, timeout=22.0)
                    if r_new.status_code == 200:
                        d_new = r_new.json()
                        new_ok = bool(d_new.get("ok"))
                        if isinstance(d_new.get("state"), dict):
                            with self.state_lock:
                                self.state_cache["data"] = d_new["state"]
                                self.state_cache["ts"] = time.monotonic()
                except Exception:
                    pass
                if not new_ok:
                    with self.state_lock:
                        self.state_cache["data"] = self.cli_mod.fetch_state(self.client, self.base_url)
                        self.state_cache["ts"] = time.monotonic()
                self.emit_banner()
                self.show_toast("✓ 已清屏并开启全新对话" if new_ok else "✓ 已清屏（扩展未连，未重置网页）")
                return

            handled, expanded_prompt = self.feature_router.handle_command(
                user_in=user_in,
                console=console,
                client=self.client,
                base_url=self.base_url,
                send_turn=lambda p: stream_turn(self, p),
                fetch_state=lambda: self.cli_mod.fetch_state(self.client, self.base_url),
            )
            self.writer.flush()
            if handled:
                if expanded_prompt:
                    stream_turn(self, expanded_prompt)
                with self.state_lock:
                    self.state_cache["data"] = self.cli_mod.fetch_state(self.client, self.base_url)
                    self.state_cache["ts"] = time.monotonic()
                return

            stream_turn(self, user_in)
        finally:
            with self.busy_lock:
                was_aborted = self.busy_state["abort"].is_set()
                was_steering = bool(self.busy_state.get("steering"))
                self.busy_state["steering"] = False
                self.busy_state["busy"] = False
                self.busy_state["phase"] = ""
                self.busy_state["detail"] = ""
            self.invalidate()

            next_item: Optional[Dict[str, Any]] = None
            with self.queue_lock:
                if was_aborted and not was_steering:
                    dropped_n = len(self.pending_queue)
                    self.pending_queue.clear()
                    if dropped_n > 0:
                        self.show_toast(f"已打断当前任务并清空 {dropped_n} 条排队消息")
                elif self.pending_queue:
                    next_item = self.pending_queue.pop(0)

            if next_item is not None:
                if next_item.get("steer"):
                    # Wait for trigger_instant_abort()'s /api/turn/stop (incl. Task cancel dialog) to finish first!
                    abort_done_ev = self.busy_state.get("abort_done")
                    if abort_done_ev is not None:
                        abort_done_ev.wait(timeout=11.0)
                    deadline_s = time.monotonic() + 8.0
                    while time.monotonic() < deadline_s:
                        try:
                            rh = self.client.get(f"{self.base_url}/api/health", timeout=1.5)
                            if rh.status_code == 200 and not (rh.json() or {}).get("busy"):
                                break
                        except Exception:
                            break
                        time.sleep(0.2)
                self.submit(str(next_item.get("display") or ""), str(next_item.get("expanded") or ""))
