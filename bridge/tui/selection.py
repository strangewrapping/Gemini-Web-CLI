"""Selection geometry, highlight rendering, and Rich-to-transcript ANSI stream writer."""

from __future__ import annotations

import io
import threading
from typing import Any, List, Optional, Tuple

from prompt_toolkit.formatted_text import StyleAndTextTuples


def normalize_selection(
    anchor: Optional[Tuple[int, int]], end: Optional[Tuple[int, int]]
) -> Optional[Tuple[Tuple[int, int], Tuple[int, int]]]:
    if not anchor or not end or anchor == end:
        return None
    return (anchor, end) if anchor <= end else (end, anchor)


def clamp_point(abs_row: int, col: int, rows: List[StyleAndTextTuples]) -> Tuple[int, int]:
    """Clamp (row, char_col) using exact character index matching prompt_toolkit Window.mouse_handler()."""
    if not rows or abs_row < 0:
        return (0, 0)
    if abs_row >= len(rows):
        last_r = len(rows) - 1
        return (last_r, max(0, sum(len(txt) for _, txt in rows[last_r]) - 1))
    char_len = sum(len(txt) for _, txt in rows[abs_row])
    return (abs_row, max(0, min(max(0, char_len - 1), col)))


def extract_selected_text(
    rows: List[StyleAndTextTuples], sel: Optional[Tuple[Tuple[int, int], Tuple[int, int]]]
) -> str:
    if not sel or not rows:
        return ""
    (r0, c0), (r1, c1) = sel
    r0 = max(0, min(len(rows) - 1, r0))
    r1 = max(0, min(len(rows) - 1, r1))
    out_lines: List[str] = []
    for r in range(r0, r1 + 1):
        col_start = c0 if r == r0 else 0
        col_end = c1 if r == r1 else 10**9
        char_idx = 0
        chars: List[str] = []
        for _, txt in rows[r]:
            for ch in txt:
                if col_start <= char_idx <= col_end:
                    chars.append(ch)
                char_idx += 1
        out_lines.append("".join(chars).rstrip())
    return "\n".join(out_lines).strip()


def apply_selection_highlight(
    frags: StyleAndTextTuples,
    abs_row: int,
    sel: Tuple[Tuple[int, int], Tuple[int, int]],
    sel_style: str,
) -> StyleAndTextTuples:
    (r0, c0), (r1, c1) = sel
    if abs_row < r0 or abs_row > r1:
        return frags
    col_start = c0 if abs_row == r0 else 0
    col_end = c1 if abs_row == r1 else 10**9
    out: StyleAndTextTuples = []
    char_idx = 0
    for style, txt in frags:
        if not txt:
            continue
        buf: List[str] = []
        buf_sel: Optional[bool] = None
        for ch in txt:
            in_sel = col_start <= char_idx <= col_end
            if buf_sel is not None and in_sel != buf_sel:
                out.append((sel_style if buf_sel else style, "".join(buf)))
                buf = []
            buf.append(ch)
            buf_sel = in_sel
            char_idx += 1
        if buf:
            out.append((sel_style if buf_sel else style, "".join(buf)))
    return out


class TranscriptStreamWriter(io.TextIOBase):
    """Capture Rich Console true-color ANSI output directly into TranscriptControl."""

    def __init__(self, transcript: Any) -> None:
        self._transcript = transcript
        self._buf = ""
        self._lock = threading.Lock()

    def write(self, s: str) -> int:
        if not s:
            return 0
        with self._lock:
            self._buf += s
            if "\n" in self._buf:
                lines = self._buf.split("\n")
                self._buf = lines.pop()
                self._transcript.append_ansi_lines("\n".join(lines))
        return len(s)

    def flush(self) -> None:
        with self._lock:
            if self._buf:
                rem = self._buf
                self._buf = ""
                self._transcript.append_ansi_lines(rem)
