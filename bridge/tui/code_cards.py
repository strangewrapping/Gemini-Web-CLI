"""Line-buffered Markdown streamer with framed collapsible code cards and CJK tables."""

from __future__ import annotations

import re
import threading
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

from prompt_toolkit.utils import get_cwidth

from bridge.i18n import get_language

from .clipboard import clipboard_set
from .retheme import fit_ansi_to_width
from .transcript import TranscriptControl


class TuiMarkdownStreamer:
    """Streams Markdown prose, Rich CJK tables, and Antigravity-style collapsible code cards."""

    PREVIEW_LINES = 5

    def __init__(
        self,
        transcript: TranscriptControl,
        cli_mod: Any,
        *,
        on_copy_code: Optional[Callable[[str, str], None]] = None,
        code_blocks_store: Optional[List[Dict[str, str]]] = None,
    ) -> None:
        self._transcript = transcript
        self._cli = cli_mod
        self._on_copy_code = on_copy_code
        self._code_blocks_store = code_blocks_store
        self.in_code = False
        self.code_lang = ""
        self._code_fence_len = 3
        self._code_lines: List[str] = []
        self._code_hl_lines: List[str] = []
        self._code_block_id: str = ""
        self._code_box_w: int = 72
        self.line_buf = ""
        self.table_buf: List[str] = []
        self.in_table = False
        self._prev_blank = True

    def is_inside_collapsed_code(self) -> bool:
        return self.in_code and len(self._code_lines) >= self.PREVIEW_LINES

    def _render_code_card_block(
        self,
        block_id: str,
        label: str,
        raw_lines: List[str],
        hl_lines: List[str],
        box_w: int,
        *,
        expanded: bool,
        streaming: bool,
        copied: bool,
        on_copy: Optional[Callable[[], None]] = None,
        on_toggle: Optional[Callable[[], None]] = None,
    ) -> None:
        is_light = self._cli.get_ui_theme() == "light"
        is_en = get_language() == "en"
        inner_w = max(30, box_w - 2)
        content_w = inner_w - 2

        if is_light:
            b_fg = "\033[38;2;197;192;181m"
            bg = "\033[48;2;239;236;228m"
            code_fg = "\033[38;2;24;24;27m"
            lbl_sgr = "\033[1;38;2;63;63;70m"
            meta_sgr = "\033[38;2;113;113;122m"
            icon_sgr = "\033[1;38;2;4;120;87m" if copied else "\033[38;2;82;82;91m"
            dots_sgr = "\033[1;38;2;24;24;27m"
            hint_sgr = "\033[38;2;113;113;122m"
        else:
            b_fg = "\033[38;2;63;68;102m"
            bg = "\033[48;2;17;20;38m"
            code_fg = "\033[38;2;226;232;240m"
            lbl_sgr = "\033[1;38;2;203;213;225m"
            meta_sgr = "\033[38;2;100;116;139m"
            icon_sgr = "\033[1;38;2;74;222;128m" if copied else "\033[38;2;148;163;184m"
            dots_sgr = "\033[1;38;2;226;232;240m"
            hint_sgr = "\033[38;2;100;116;139m"

        total_n = len(raw_lines)
        count_txt = (f" · {total_n} lines" if is_en else f" · {total_n} 行") if total_n > 0 else ""
        icon_char = "✓" if copied else "❏"

        left_plain = f" {label}{count_txt}"
        right_plain = f"{icon_char} "
        left_w = sum(max(1, get_cwidth(c)) for c in left_plain)
        right_w = sum(max(1, get_cwidth(c)) for c in right_plain)
        gap_n = max(1, inner_w - left_w - right_w)
        hdr_row = (
            f"{b_fg}│\033[0m{bg} {lbl_sgr}{label}{meta_sgr}{count_txt}"
            f"{' ' * gap_n}{icon_sgr}{icon_char}\033[0m{bg} {b_fg}│\033[0m"
        )
        icon_char_idx = 1 + len(left_plain) + gap_n

        top_border = f"{b_fg}╭{'─' * inner_w}╮\033[0m"
        mid_border = f"{b_fg}├{'─' * inner_w}┤\033[0m"
        bot_border = f"{b_fg}╰{'─' * inner_w}╯\033[0m"

        out_lines: List[str] = [top_border, hdr_row, mid_border]
        rel_actions: Dict[int, List[Tuple[int, int, Callable[[], None]]]] = {}
        if on_copy is not None:
            rel_actions[1] = [(max(1, icon_char_idx - 2), icon_char_idx + 2, on_copy)]

        collapsible = total_n > self.PREVIEW_LINES
        show_lines = hl_lines if (expanded or not collapsible) else hl_lines[: self.PREVIEW_LINES]
        if not show_lines:
            empty_body = fit_ansi_to_width("", content_w, bg, code_fg)
            out_lines.append(f"{b_fg}│\033[0m{bg} {empty_body} \033[0m{b_fg}│\033[0m")
        else:
            for hline in show_lines:
                fitted = fit_ansi_to_width(hline, content_w, bg, code_fg)
                out_lines.append(f"{b_fg}│\033[0m{bg} {fitted} \033[0m{b_fg}│\033[0m")

        if collapsible and not expanded:
            hidden_n = total_n - self.PREVIEW_LINES
            dots = "•••"
            if streaming:
                hint = f"  +{hidden_n} lines …" if is_en else f"  +{hidden_n} 行 …"
            else:
                hint = f"  +{hidden_n} lines  ▾" if is_en else f"  +{hidden_n} 行  ▾"
            row_plain = f" {dots}{hint}"
            row_w = sum(max(1, get_cwidth(c)) for c in row_plain)
            pad_n = max(0, content_w - row_w)
            toggle_row = f"{b_fg}│\033[0m{bg}  {dots_sgr}{dots}{hint_sgr}{hint}{' ' * pad_n} \033[0m{b_fg}│\033[0m"
            toggle_rel_idx = len(out_lines)
            out_lines.append(toggle_row)
            if on_toggle is not None and not streaming:
                rel_actions[toggle_rel_idx] = [(1, len(row_plain) + pad_n + 2, on_toggle)]
        elif collapsible and expanded:
            hint = f"▴ Collapse ({total_n} lines)" if is_en else f"▴ 收起 ({total_n} 行)"
            row_plain = f" {hint}"
            row_w = sum(max(1, get_cwidth(c)) for c in row_plain)
            pad_n = max(0, content_w - row_w)
            toggle_row = f"{b_fg}│\033[0m{bg}  {hint_sgr}{hint}{' ' * pad_n} \033[0m{b_fg}│\033[0m"
            toggle_rel_idx = len(out_lines)
            out_lines.append(toggle_row)
            if on_toggle is not None:
                rel_actions[toggle_rel_idx] = [(1, len(row_plain) + pad_n + 2, on_toggle)]

        out_lines.append(bot_border)
        self._transcript.upsert_block(block_id, out_lines, rel_actions)

    def _finalize_code_block(self) -> None:
        raw_lines = list(self._code_lines)
        hl_lines = list(self._code_hl_lines)
        raw_code = "\n".join(raw_lines)
        lang_label = self.code_lang or "text"
        bid = self._code_block_id
        box_w = self._code_box_w
        if self._code_blocks_store is not None and raw_code.strip():
            self._code_blocks_store.append({"lang": lang_label, "code": raw_code})

        card_state: Dict[str, Any] = {
            "expanded": False,
            "copied": False,
            "theme": self._cli.get_ui_theme(),
            "hl_lines": hl_lines,
        }

        def _rerender() -> None:
            cur_theme = self._cli.get_ui_theme()
            if card_state["theme"] != cur_theme:
                card_state["hl_lines"] = [self._cli._highlight_code_raw(ln, lang_label) for ln in raw_lines]
                card_state["theme"] = cur_theme
            self._render_code_card_block(
                bid,
                lang_label,
                raw_lines,
                card_state["hl_lines"],
                box_w,
                expanded=card_state["expanded"],
                streaming=False,
                copied=card_state["copied"],
                on_copy=_do_copy,
                on_toggle=_do_toggle,
            )

        def _do_copy() -> None:
            if not raw_code:
                return
            if clipboard_set(raw_code):
                card_state["copied"] = True
                _rerender()
                if callable(self._on_copy_code):
                    self._on_copy_code(lang_label, raw_code)

                def _reset_icon() -> None:
                    card_state["copied"] = False
                    _rerender()

                t_reset = threading.Timer(1.8, _reset_icon)
                t_reset.daemon = True
                t_reset.start()

        def _do_toggle() -> None:
            card_state["expanded"] = not card_state["expanded"]
            _rerender()

        if bid:
            _rerender()
            self._transcript.register_theme_listener(_rerender)

        self.in_code = False
        self.code_lang = ""
        self._code_fence_len = 3
        self._code_lines = []
        self._code_hl_lines = []
        self._code_block_id = ""
        self._prev_blank = False

    def _flush_table(self) -> None:
        if not self.table_buf:
            return
        buffered = self.table_buf
        was_table = self.in_table
        self.table_buf = []
        self.in_table = False
        if was_table and len(buffered) >= 2:
            w = max(48, self._transcript.last_width - 2)
            rendered = self._cli._render_markdown_table_ansi(buffered, width=w)
            self._transcript.append_ansi_lines("\n".join(rendered))
        else:
            out = [self._cli._style_inline_markdown(ln) for ln in buffered]
            self._transcript.append_ansi_lines("\n".join(out))
        self._prev_blank = False

    def _emit_line(self, line: str) -> None:
        stripped = line.strip()
        if not self.in_code:
            open_m = re.match(r"^(`{3,})(.*)$", stripped)
            if open_m:
                self._flush_table()
                self.in_code = True
                self._code_fence_len = len(open_m.group(1))
                self.code_lang = open_m.group(2).strip()
                self._code_lines = []
                self._code_hl_lines = []
                self._code_block_id = f"code_{uuid.uuid4().hex[:8]}"
                label = self.code_lang or "text"
                self._code_box_w = min(max(56, self._transcript.last_width - 4), 94)
                if not self._prev_blank:
                    self._transcript.append_ansi_lines("")
                self._render_code_card_block(
                    self._code_block_id,
                    label,
                    [],
                    [],
                    self._code_box_w,
                    expanded=False,
                    streaming=True,
                    copied=False,
                )
                self._prev_blank = False
                return
        else:
            close_m = re.match(r"^(`{3,})$", stripped)
            if close_m and len(close_m.group(1)) >= self._code_fence_len:
                self._finalize_code_block()
                return

        if self.in_code:
            self._code_lines.append(line)
            self._code_hl_lines.append(self._cli._highlight_code_raw(line, self.code_lang))
            n = len(self._code_lines)
            if n <= self.PREVIEW_LINES + 1 or (n % 3 == 0):
                self._render_code_card_block(
                    self._code_block_id,
                    self.code_lang or "text",
                    self._code_lines,
                    self._code_hl_lines,
                    self._code_box_w,
                    expanded=False,
                    streaming=True,
                    copied=False,
                )
            return

        if self.in_table:
            if self._cli._is_table_candidate_line(line):
                self.table_buf.append(line)
                return
            self._flush_table()

        if self.table_buf:
            if self._cli._is_table_separator_line(line):
                self.table_buf.append(line)
                self.in_table = True
                return
            self._flush_table()

        if self._cli._is_table_candidate_line(line):
            self.table_buf.append(line)
            return

        if re.match(r"^#{1,6}\s+", line) and not self._prev_blank:
            self._transcript.append_ansi_lines("")

        self._transcript.append_ansi_lines(self._cli._style_inline_markdown(line))
        self._prev_blank = (stripped == "")

    def feed(self, delta: str) -> None:
        self.line_buf += delta
        while "\n" in self.line_buf:
            line, self.line_buf = self.line_buf.split("\n", 1)
            self._emit_line(line)
        if self.line_buf and not self.in_code and not self.in_table and not self.table_buf:
            if not self.line_buf.lstrip().startswith("```") and "|" not in self.line_buf:
                self._transcript.set_live_partial(self._cli._style_inline_markdown(self.line_buf))
            else:
                self._transcript.set_live_partial(None)
        else:
            self._transcript.set_live_partial(None)

    def flush(self) -> None:
        self._transcript.set_live_partial(None)
        if self.line_buf:
            trailing = self.line_buf
            self.line_buf = ""
            if self.in_code:
                close_m = re.match(r"^(`{3,})$", trailing.strip())
                if close_m and len(close_m.group(1)) >= self._code_fence_len:
                    self._finalize_code_block()
                else:
                    self._code_lines.append(trailing)
                    self._code_hl_lines.append(self._cli._highlight_code_raw(trailing, self.code_lang))
                    self._finalize_code_block()
            else:
                self._emit_line(trailing)
        elif self.in_code:
            self._finalize_code_block()
        self._flush_table()
