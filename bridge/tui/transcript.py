"""Scrollable true-color transcript pane with CJK-exact drag selection and collapsible blocks."""

from __future__ import annotations

import shutil
import threading
from typing import Callable, Dict, List, Optional, Tuple

from prompt_toolkit.data_structures import Point
from prompt_toolkit.formatted_text import ANSI, StyleAndTextTuples, to_formatted_text
from prompt_toolkit.layout.controls import UIContent, UIControl
from prompt_toolkit.mouse_events import MouseButton, MouseEvent, MouseEventType
from prompt_toolkit.utils import get_cwidth

from .retheme import retheme_pt_style_str, sanitize_ansi_for_pt, wrap_fragments
from .selection import (
    TranscriptStreamWriter,
    apply_selection_highlight,
    clamp_point,
    extract_selected_text,
    normalize_selection,
)

__all__ = ["TranscriptControl", "TranscriptStreamWriter"]


class TranscriptControl(UIControl):
    """Thread-safe, O(visible_height) scrollable ANSI/Rich transcript pane."""

    def __init__(
        self,
        on_change: Callable[[], None],
        on_copy: Optional[Callable[[str], None]] = None,
        on_right_click: Optional[Callable[[], None]] = None,
    ) -> None:
        self._on_change = on_change
        self._on_copy = on_copy
        self._on_right_click = on_right_click
        self._lock = threading.RLock()
        self._logical_lines: List[StyleAndTextTuples] = []
        self._logical_blocks: List[Optional[str]] = []
        self._logical_full_bg: List[Optional[str]] = []
        self._theme_listeners: List[Callable[[], None]] = []
        self._wrap_cache_width: int = 0
        self._wrapped_rows: List[StyleAndTextTuples] = []
        self._wrapped_row_to_logical: List[int] = []
        self._line_actions: Dict[int, List[Tuple[int, int, Callable[[], None]]]] = {}
        self._live_line: Optional[StyleAndTextTuples] = None
        self._scroll_top: int = 0
        self._follow_bottom: bool = True
        term_sz = shutil.get_terminal_size((100, 30))
        self._last_height: int = max(10, term_sz.lines - 5)
        self._last_width: int = max(48, term_sz.columns)
        self._sel_anchor: Optional[Tuple[int, int]] = None
        self._sel_end: Optional[Tuple[int, int]] = None
        self._dragging: bool = False
        self._drag_view_y: int = 0
        self._drag_view_x: int = 0
        self._sel_style: str = "bg:#4c1d95 #ffffff"

    @property
    def follow_bottom(self) -> bool:
        with self._lock:
            return self._follow_bottom

    @property
    def last_width(self) -> int:
        with self._lock:
            return max(48, self._last_width)

    def clear(self) -> None:
        with self._lock:
            self._logical_lines.clear()
            self._logical_blocks.clear()
            self._logical_full_bg.clear()
            self._theme_listeners.clear()
            self._wrapped_rows.clear()
            self._wrapped_row_to_logical.clear()
            self._line_actions.clear()
            self._live_line = None
            self._scroll_top = 0
            self._follow_bottom = True
            self._sel_anchor = None
            self._sel_end = None
            self._dragging = False
        self._on_change()

    def register_theme_listener(self, cb: Callable[[], None]) -> None:
        with self._lock:
            self._theme_listeners.append(cb)

    def retheme(self, target_theme: str) -> None:
        t_key = "light" if str(target_theme).lower() == "light" else "dark"
        with self._lock:
            new_logical: List[StyleAndTextTuples] = []
            for l_idx, frags in enumerate(self._logical_lines):
                bid = self._logical_blocks[l_idx] if l_idx < len(self._logical_blocks) else None
                if bid and (bid.startswith("code_") or bid.startswith("media_")):
                    new_logical.append(frags)
                else:
                    new_logical.append([(retheme_pt_style_str(st, t_key), txt) for st, txt in frags])
            self._logical_lines = new_logical
            self._logical_full_bg = [
                (retheme_pt_style_str(fbg, t_key) if fbg else None) for fbg in self._logical_full_bg
            ]
            if self._live_line is not None:
                self._live_line = [(retheme_pt_style_str(st, t_key), txt) for st, txt in self._live_line]
            self._wrap_cache_width = 0
            listeners = list(self._theme_listeners)
        for cb in listeners:
            try:
                cb()
            except Exception:
                pass
        self._on_change()

    def _trim_history_locked(self) -> int:
        if len(self._logical_lines) <= 6000:
            return 0
        trim = len(self._logical_lines) - 5000
        self._logical_lines = self._logical_lines[trim:]
        self._logical_blocks = self._logical_blocks[trim:]
        self._logical_full_bg = self._logical_full_bg[trim:]
        self._line_actions = {k - trim: v for k, v in self._line_actions.items() if k >= trim}
        self._wrap_cache_width = 0
        return trim

    def append_ansi_lines(
        self,
        ansi_text: str,
        *,
        block_id: Optional[str] = None,
        full_bg: Optional[str] = None,
    ) -> int:
        clean = sanitize_ansi_for_pt(ansi_text)
        parsed = [to_formatted_text(ANSI(ln)) if ln else [("", "")] for ln in clean.split("\n")]
        with self._lock:
            first_idx = len(self._logical_lines)
            for frags in parsed:
                l_idx = len(self._logical_lines)
                self._logical_lines.append(frags)
                self._logical_blocks.append(block_id)
                self._logical_full_bg.append(full_bg)
                if self._wrap_cache_width > 0:
                    w_rows = wrap_fragments(frags, self._wrap_cache_width)
                    self._wrapped_rows.extend(w_rows)
                    self._wrapped_row_to_logical.extend([l_idx] * len(w_rows))
            trim = self._trim_history_locked()
            first_idx = max(0, first_idx - trim)
        self._on_change()
        return first_idx

    def upsert_block(
        self,
        block_id: str,
        ansi_lines: List[str],
        rel_actions: Optional[Dict[int, List[Tuple[int, int, Callable[[], None]]]]] = None,
        full_bg: Optional[str] = None,
    ) -> None:
        parsed = [to_formatted_text(ANSI(sanitize_ansi_for_pt(ln))) if ln else [("", "")] for ln in ansi_lines]
        with self._lock:
            start, end = -1, -1
            for i, bid in enumerate(self._logical_blocks):
                if bid == block_id:
                    if start == -1:
                        start = i
                    end = i + 1
            if start == -1:
                start = len(self._logical_lines)
                self._logical_lines.extend(parsed)
                self._logical_blocks.extend([block_id] * len(parsed))
                self._logical_full_bg.extend([full_bg] * len(parsed))
                if self._wrap_cache_width > 0:
                    for offset, frags in enumerate(parsed):
                        w_rows = wrap_fragments(frags, self._wrap_cache_width)
                        self._wrapped_rows.extend(w_rows)
                        self._wrapped_row_to_logical.extend([start + offset] * len(w_rows))
                if rel_actions:
                    for rel_idx, acts in rel_actions.items():
                        self._line_actions[start + rel_idx] = list(acts)
                self._trim_history_locked()
            else:
                delta = len(parsed) - (end - start)
                self._logical_lines[start:end] = parsed
                self._logical_blocks[start:end] = [block_id] * len(parsed)
                self._logical_full_bg[start:end] = [full_bg] * len(parsed)
                new_actions: Dict[int, List[Tuple[int, int, Callable[[], None]]]] = {}
                for k, v in self._line_actions.items():
                    if k < start:
                        new_actions[k] = v
                    elif k >= end:
                        new_actions[k + delta] = v
                if rel_actions:
                    for rel_idx, acts in rel_actions.items():
                        new_actions[start + rel_idx] = list(acts)
                self._line_actions = new_actions
                self._wrap_cache_width = 0
                if delta != 0:
                    self._sel_anchor = None
                    self._sel_end = None
                    self._dragging = False
        self._on_change()

    def set_live_partial(self, ansi_line: Optional[str]) -> None:
        parsed = None if ansi_line is None else (
            to_formatted_text(ANSI(sanitize_ansi_for_pt(ansi_line))) if ansi_line else [("", "")]
        )
        with self._lock:
            self._live_line = parsed
        self._on_change()

    def scroll_by(self, delta: int) -> None:
        with self._lock:
            total = self._total_rows_locked()
            max_top = max(0, total - self._last_height)
            if self._follow_bottom:
                self._scroll_top = max_top
            self._scroll_top = max(0, min(max_top, self._scroll_top + delta))
            self._follow_bottom = self._scroll_top >= max_top
        self._on_change()

    def scroll_to_bottom(self) -> None:
        with self._lock:
            self._follow_bottom = True
        self._on_change()

    def _rebuild_cache_if_needed(self, width: int) -> None:
        if self._wrap_cache_width == width:
            return
        wrapped: List[StyleAndTextTuples] = []
        row_map: List[int] = []
        for l_idx, frags in enumerate(self._logical_lines):
            w_rows = wrap_fragments(frags, width)
            wrapped.extend(w_rows)
            row_map.extend([l_idx] * len(w_rows))
        self._wrapped_rows = wrapped
        self._wrapped_row_to_logical = row_map
        self._wrap_cache_width = width

    def _total_rows_locked(self) -> int:
        extra = len(wrap_fragments(self._live_line, self._wrap_cache_width)) if (self._live_line is not None and self._wrap_cache_width > 0) else 0
        return len(self._wrapped_rows) + extra

    def _all_rows_locked(self) -> List[StyleAndTextTuples]:
        rows = list(self._wrapped_rows)
        if self._live_line is not None and self._wrap_cache_width > 0:
            rows.extend(wrap_fragments(self._live_line, self._wrap_cache_width))
        return rows

    def has_selection(self) -> bool:
        with self._lock:
            return normalize_selection(self._sel_anchor, self._sel_end) is not None

    def clear_selection(self) -> bool:
        with self._lock:
            had = self._sel_anchor is not None or self._sel_end is not None or self._dragging
            self._sel_anchor = None
            self._sel_end = None
            self._dragging = False
        if had:
            self._on_change()
        return had

    def get_selected_text(self) -> str:
        with self._lock:
            return extract_selected_text(self._all_rows_locked(), normalize_selection(self._sel_anchor, self._sel_end))

    def tick_drag_autoscroll(self) -> bool:
        scrolled = False
        with self._lock:
            if not self._dragging:
                return False
            rows = self._all_rows_locked()
            max_top = max(0, len(rows) - self._last_height)
            if self._drag_view_y <= 1 and self._scroll_top > 0:
                self._scroll_top = max(0, self._scroll_top - 1)
                self._follow_bottom = False
                self._sel_end = clamp_point(self._scroll_top + max(0, self._drag_view_y), self._drag_view_x, rows)
                scrolled = True
            elif self._drag_view_y >= max(1, self._last_height - 2) and self._scroll_top < max_top:
                self._scroll_top = min(max_top, self._scroll_top + 1)
                if self._scroll_top >= max_top:
                    self._follow_bottom = True
                self._sel_end = clamp_point(self._scroll_top + self._drag_view_y, self._drag_view_x, rows)
                scrolled = True
        if scrolled:
            self._on_change()
        return scrolled

    def create_content(self, width: int, height: int) -> UIContent:
        safe_w, safe_h = max(20, width), max(1, height)
        with self._lock:
            self._last_width, self._last_height = safe_w, safe_h
            self._rebuild_cache_if_needed(safe_w)
            rows = self._all_rows_locked()
            total = len(rows)
            max_top = max(0, total - safe_h)
            self._scroll_top = max_top if self._follow_bottom else max(0, min(max_top, self._scroll_top))
            if self._scroll_top >= max_top:
                self._follow_bottom = True

            start = self._scroll_top
            sel = normalize_selection(self._sel_anchor, self._sel_end)
            visible: List[StyleAndTextTuples] = []
            for offset in range(min(safe_h, max(0, total - start))):
                abs_r = start + offset
                row_frags = rows[abs_r]
                if abs_r < len(self._wrapped_row_to_logical):
                    l_idx = self._wrapped_row_to_logical[abs_r]
                    fbg = self._logical_full_bg[l_idx] if l_idx < len(self._logical_full_bg) else None
                    if fbg:
                        row_w = sum(max(1, get_cwidth(ch)) for _, txt in row_frags for ch in txt)
                        if row_w < safe_w:
                            row_frags = list(row_frags) + [(fbg, " " * (safe_w - row_w))]
                if sel is not None:
                    row_frags = apply_selection_highlight(row_frags, abs_r, sel, self._sel_style)
                if not any(txt for _, txt in row_frags):
                    row_frags = [("", " ")]
                visible.append(row_frags)
            while len(visible) < safe_h:
                visible.append([("", " ")])

        return UIContent(
            get_line=lambda idx: visible[idx] if 0 <= idx < len(visible) else [("", " ")],
            line_count=len(visible),
            cursor_position=Point(0, 0),
            show_cursor=False,
        )

    def mouse_handler(self, mouse_event: MouseEvent):
        if mouse_event.event_type in (MouseEventType.SCROLL_UP, MouseEventType.SCROLL_DOWN):
            self.scroll_by(-4 if mouse_event.event_type == MouseEventType.SCROLL_UP else 4)
            with self._lock:
                if self._dragging:
                    self._sel_end = clamp_point(self._scroll_top + self._drag_view_y, self._drag_view_x, self._all_rows_locked())
            self._on_change()
            return None
        if mouse_event.event_type == MouseEventType.MOUSE_DOWN and mouse_event.button == MouseButton.LEFT:
            with self._lock:
                self._drag_view_y, self._drag_view_x = mouse_event.position.y, mouse_event.position.x
                pt = clamp_point(self._scroll_top + mouse_event.position.y, mouse_event.position.x, self._all_rows_locked())
                self._sel_anchor = self._sel_end = pt
                self._dragging = True
            self._on_change()
            return None
        if mouse_event.event_type == MouseEventType.MOUSE_MOVE:
            with self._lock:
                if not self._dragging:
                    return NotImplemented
                if mouse_event.button != MouseButton.LEFT:
                    self._dragging = False
                    return NotImplemented
                rows = self._all_rows_locked()
                vy, vx = mouse_event.position.y, mouse_event.position.x
                self._drag_view_y, self._drag_view_x = vy, vx
                max_top = max(0, len(rows) - self._last_height)
                scrolled = False
                if vy <= 1 and self._scroll_top > 0:
                    self._scroll_top = max(0, self._scroll_top - 1)
                    self._follow_bottom = False
                    scrolled = True
                elif vy >= max(1, self._last_height - 2) and self._scroll_top < max_top:
                    self._scroll_top = min(max_top, self._scroll_top + 1)
                    if self._scroll_top >= max_top:
                        self._follow_bottom = True
                    scrolled = True
                new_end = clamp_point(self._scroll_top + vy, vx, rows)
                if new_end == self._sel_end and not scrolled:
                    return NotImplemented
                self._sel_end = new_end
            self._on_change()
            return None
        if mouse_event.event_type == MouseEventType.MOUSE_UP:
            if mouse_event.button == MouseButton.RIGHT:
                if callable(self._on_right_click):
                    self._on_right_click()
                return None
            clicked_cb: Optional[Callable[[], None]] = None
            with self._lock:
                if self._dragging:
                    self._dragging = False
                    click_abs_r = self._scroll_top + mouse_event.position.y
                    click_x = mouse_event.position.x
                    self._sel_end = clamp_point(click_abs_r, click_x, self._all_rows_locked())
                    if self._sel_anchor == self._sel_end:
                        self._sel_anchor = self._sel_end = None
                        if 0 <= click_abs_r < len(self._wrapped_row_to_logical):
                            l_idx = self._wrapped_row_to_logical[click_abs_r]
                            for c0, c1, cb in self._line_actions.get(l_idx, ()):
                                if c0 <= click_x <= c1:
                                    clicked_cb = cb
                                    break
            if clicked_cb is not None:
                try:
                    clicked_cb()
                except Exception:
                    pass
            self._on_change()
            return None
        return NotImplemented
