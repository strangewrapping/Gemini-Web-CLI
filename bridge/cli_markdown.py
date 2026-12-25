"""ANSI Markdown styling, Pygments syntax highlighting, and rounded CJK table rendering."""

from __future__ import annotations

import io
import re
import shutil
import sys
import time
from typing import Optional

from pygments import highlight as pygments_highlight
from pygments.formatters import TerminalTrueColorFormatter
from pygments.lexers import TextLexer, get_lexer_by_name
from rich import box
from rich.cells import cell_len
from rich.console import Console
from rich.table import Table
from rich.text import Text

from bridge.i18n import t

from .cli_theme import get_ui_theme, theme_colors


def _highlight_code_raw(code_line: str, lang: str) -> str:
    """Syntax-highlight a single code line without left border prefix (for framed TUI code cards)."""
    try:
        lexer = get_lexer_by_name(lang, stripnl=False) if lang else TextLexer(stripnl=False)
    except Exception:
        lexer = TextLexer(stripnl=False)
    formatter = TerminalTrueColorFormatter(style="friendly" if get_ui_theme() == "light" else "one-dark")
    return pygments_highlight(code_line, lexer, formatter).rstrip("\r\n")


def _highlight_code_line(code_line: str, lang: str) -> str:
    highlighted = _highlight_code_raw(code_line, lang)
    bar = "\033[38;2;37;99;235m│\033[0m" if get_ui_theme() == "light" else "\033[38;2;124;58;237m│\033[0m"
    return f"{bar}  {highlighted}\033[0m\n"


def _format_inline_spans(text: str, *, base_ansi: str, is_light: bool) -> str:
    if not text:
        return ""
    bold_ansi = "\033[1;38;2;9;9;11m" if is_light else "\033[1;38;2;248;250;252m"
    code_ansi = "\033[38;2;30;58;138;48;2;235;231;220m" if is_light else "\033[38;2;147;197;253;48;2;24;32;54m"
    link_ansi = "\033[4;38;2;37;99;235m" if is_light else "\033[4;38;2;96;165;250m"
    url_ansi = "\033[38;2;113;113;122m" if is_light else "\033[38;2;100;116;139m"
    note_ansi = "\033[38;2;100;100;110m" if is_light else "\033[38;2;148;163;184m"

    code_slots: list[str] = []

    def _stash_code(m: re.Match[str]) -> str:
        idx = len(code_slots)
        code_slots.append(f"{code_ansi} {m.group(1)} \033[0m{base_ansi}")
        return f"\x00CODE{idx}\x00"

    out = re.sub(r"`([^`]+)`", _stash_code, text)
    out = re.sub(
        r"\[([^\]]+)\]\((https?://[^)]+)\)",
        lambda m: f"{link_ansi}{m.group(1)}\033[0m{url_ansi} ({m.group(2)})\033[0m{base_ansi}",
        out,
    )
    out = re.sub(r"\*\*(.+?)\*\*", lambda m: f"{bold_ansi}{m.group(1)}\033[0m{base_ansi}", out)
    out = re.sub(r"(?<!\*)\*([^*\n]+?)\*(?!\*)", lambda m: f"{note_ansi}{m.group(1)}\033[0m{base_ansi}", out)
    for idx, rendered in enumerate(code_slots):
        out = out.replace(f"\x00CODE{idx}\x00", rendered)
    return out


def _style_inline_markdown(line: str) -> str:
    reset = "\033[0m"
    is_light = get_ui_theme() == "light"
    body_ansi = "\033[38;2;39;39;42m" if is_light else "\033[38;2;203;213;225m"

    if re.match(r"^\s*>\s*\[Gemini Web:\s*invoking MCP tool\.\.\.\]\s*$", line, re.IGNORECASE):
        col = "\033[38;2;37;99;235m" if is_light else "\033[38;2;56;189;248m"
        return f"{col}  ⚙  正在调用本地 MCP 工具...{reset}"

    if re.match(r"^\s*(?:[-*_]\s*){3,}$", line):
        rule_c = "\033[38;2;203;200;190m" if is_light else "\033[38;2;63;63;96m"
        return f"{rule_c}" + "─" * 56 + reset

    hm = re.match(r"^(#{1,6})\s+(.*)$", line)
    if hm:
        lvl = len(hm.group(1))
        bar_c = "\033[38;2;37;99;235m" if is_light else "\033[38;2;56;189;248m"
        if lvl >= 3:
            bar_c = "\033[38;2;255;46;136m" if is_light else "\033[38;2;192;132;252m"
        hdr_ansi = "\033[1;38;2;17;24;39m" if is_light else "\033[1;38;2;248;250;252m"
        marker = "▌ " if lvl <= 2 else "▎ "
        body = _format_inline_spans(hm.group(2).strip(), base_ansi=hdr_ansi, is_light=is_light)
        return f"{bar_c}{marker}{reset}{hdr_ansi}{body}{reset}"

    qm = re.match(r"^(\s*)>\s?(.*)$", line)
    if qm:
        bar_c = "\033[38;2;161;161;170m" if is_light else "\033[38;2;100;116;139m"
        q_ansi = "\033[38;2;82;82;91m" if is_light else "\033[38;2;148;163;184m"
        body = _format_inline_spans(qm.group(2), base_ansi=q_ansi, is_light=is_light)
        return f"{qm.group(1)}{bar_c}│ {reset}{q_ansi}{body}{reset}"

    bm = re.match(r"^(\s*)([-*])\s+(.*)$", line)
    if bm:
        dot_c = "\033[38;2;255;46;136m" if is_light else "\033[38;2;96;165;250m"
        body = _format_inline_spans(bm.group(3), base_ansi=body_ansi, is_light=is_light)
        return f"{bm.group(1)}  {dot_c}•{reset} {body_ansi}{body}{reset}"

    om = re.match(r"^(\s*)(\d+\.)\s+(.*)$", line)
    if om:
        num_c = "\033[1;38;2;37;99;235m" if is_light else "\033[1;38;2;147;197;253m"
        body = _format_inline_spans(om.group(3), base_ansi=body_ansi, is_light=is_light)
        return f"{om.group(1)}  {num_c}{om.group(2)}{reset} {body_ansi}{body}{reset}"

    return f"{body_ansi}{_format_inline_spans(line, base_ansi=body_ansi, is_light=is_light)}{reset}"


_INLINE_CELL_TOKEN_RE = re.compile(
    r"\[([^\]]+)\]\((https?://[^)]+)\)|`([^`]+)`|\*\*([^*]+)\*\*|\*([^*]+)\*|<br\s*/?>"
)
_TABLE_SEP_CELL_RE = re.compile(r"^\s*:?-{2,}:?\s*$")


def _is_table_candidate_line(line: str) -> bool:
    s = line.strip()
    return bool(s and "|" in s)


def _split_table_row(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith(r"\|"):
        s = s[:-1]
    return [cell.strip().replace(r"\|", "|") for cell in re.split(r"(?<!\\)\|", s)]


def _is_table_separator_line(line: str) -> bool:
    s = line.strip()
    if not s or "|" not in s:
        return False
    has_outer_pipes = s.startswith("|") or s.endswith("|")
    cells = _split_table_row(s)
    if not cells or (not has_outer_pipes and len(cells) < 2):
        return False
    return all(bool(_TABLE_SEP_CELL_RE.match(c)) for c in cells)


def _parse_table_alignments(sep_line: str) -> list[str]:
    aligns: list[str] = []
    for c in _split_table_row(sep_line):
        t_s = c.strip()
        if t_s.startswith(":") and t_s.endswith(":"):
            aligns.append("center")
        elif t_s.endswith(":"):
            aligns.append("right")
        else:
            aligns.append("left")
    return aligns


def _normalize_cell_markdown(cell: str) -> str:
    s = cell or ""
    s = re.sub(r"`\[([^\]]+)\]\((https?://[^)]+)\)`", r"[\1](\2)", s)
    s = re.sub(
        r"\[([^\]]+)\]\((https?://[^)]+)\)",
        lambda m: m.group(1) if m.group(1).strip().rstrip("/") == m.group(2).strip().rstrip("/") else m.group(0),
        s,
    )
    s = re.sub(r"\*\*`([^`]+)`\*\*", r"**\1**", s)
    s = re.sub(r"`\*\*([^*]+)\*\*`", r"**\1**", s)
    return s


def _inline_md_to_rich_text(cell: str, *, base_style: Optional[str] = None) -> Text:
    pal = theme_colors()
    is_light = get_ui_theme() == "light"
    b_style = base_style or pal["text"]
    code_style = "#1e40af" if is_light else "#7dd3fc"
    cleaned = _normalize_cell_markdown(cell)
    txt = Text()
    pos = 0
    for m in _INLINE_CELL_TOKEN_RE.finditer(cleaned):
        if m.start() > pos:
            txt.append(cleaned[pos : m.start()], style=b_style)
        if m.group(1) is not None and m.group(2) is not None:
            txt.append(m.group(1), style=f"underline {pal['cyan']} link {m.group(2)}")
        elif m.group(3) is not None:
            txt.append(m.group(3), style=code_style)
        elif m.group(4) is not None:
            txt.append(m.group(4), style=f"bold {pal['text']}")
        elif m.group(5) is not None:
            txt.append(m.group(5), style=pal["muted"])
        else:
            txt.append("\n")
        pos = m.end()
    if pos < len(cleaned):
        txt.append(cleaned[pos:], style=b_style)
    return txt


def _render_markdown_table_ansi(table_lines: list[str], *, width: Optional[int] = None) -> list[str]:
    """Render a GFM Markdown table as a soft rounded box with zebra shading."""
    if len(table_lines) < 2 or not _is_table_separator_line(table_lines[1]):
        return [_style_inline_markdown(ln) for ln in table_lines]

    headers = _split_table_row(table_lines[0])
    aligns = _parse_table_alignments(table_lines[1])
    body_rows = [_split_table_row(ln) for ln in table_lines[2:] if ln.strip()]
    col_count = len(headers) if headers else max([len(aligns)] + [len(r) for r in body_rows], default=0)
    if col_count <= 0:
        return [_style_inline_markdown(ln) for ln in table_lines]

    headers += [""] * max(0, col_count - len(headers))
    aligns += ["left"] * max(0, col_count - len(aligns))

    norm_rows: list[list[str]] = []
    for row in body_rows:
        if len(row) > col_count:
            norm_rows.append(row[: col_count - 1] + [" ".join(c for c in row[col_count - 1 :] if c)])
        else:
            norm_rows.append(row + [""] * (col_count - len(row)))
    body_rows = norm_rows

    term_w = width if width is not None else max(48, shutil.get_terminal_size((100, 24)).columns - 1)
    col_widths = [max(4, cell_len(_inline_md_to_rich_text(headers[i]).plain)) for i in range(col_count)]
    for row in body_rows:
        for i in range(min(col_count, len(row))):
            col_widths[i] = max(col_widths[i], cell_len(_inline_md_to_rich_text(row[i]).plain))
    needs_wrap = (sum(col_widths) + col_count * 3 + 1) > term_w

    is_light = get_ui_theme() == "light"
    tbl = Table(
        box=box.ROUNDED,
        border_style="#c5c0b5" if is_light else "#3f4466",
        header_style="bold #111827 on #ebe7dc" if is_light else "bold #f8fafc on #1c2138",
        row_styles=["", "on #efece4"] if is_light else ["", "on #111426"],
        show_lines=False,
        padding=(0, 1),
        expand=needs_wrap,
    )
    for idx in range(col_count):
        ratio = max(1, min(4, int((col_widths[idx] ** 0.5) / 2.2))) if needs_wrap else None
        tbl.add_column(
            _inline_md_to_rich_text(headers[idx], base_style="bold #111827" if is_light else "bold #f8fafc"),
            justify=aligns[idx],  # type: ignore[arg-type]
            overflow="fold",
            ratio=ratio,
        )
    for row in body_rows:
        tbl.add_row(*[_inline_md_to_rich_text(cell) for cell in row[:col_count]])

    buf = io.StringIO()
    Console(file=buf, force_terminal=True, color_system="truecolor", width=term_w, legacy_windows=False).print(tbl)
    return buf.getvalue().splitlines()


def _typewriter_ansi(text: str) -> None:
    if not text:
        return
    tokens = re.findall(r"\033\[[0-9;]*m|.", text, flags=re.DOTALL)
    vis_count = sum(1 for tok in tokens if not tok.startswith("\033["))
    delay = min(0.008, 0.14 / max(1, vis_count)) if vis_count > 1 else 0.0
    for tok in tokens:
        sys.stdout.write(tok)
        if not tok.startswith("\033["):
            sys.stdout.flush()
            if delay > 0.0005:
                time.sleep(delay)
    sys.stdout.flush()


def _emit_typewriter(text: str) -> None:
    cli_mod = sys.modules.get("bridge.cli")
    fn = getattr(cli_mod, "_typewriter_ansi", _typewriter_ansi) if cli_mod is not None else _typewriter_ansi
    fn(text)


class _StreamRenderer:
    """Line-buffered classic stdout Markdown & code renderer."""

    def __init__(self, *, expand_thoughts: bool = False) -> None:
        self.expand_thoughts = expand_thoughts
        self.in_thought = False
        self.thought_line_start = True
        self.thought_buf = ""
        self.thought_steps: list[str] = []
        self.thought_started_at: Optional[float] = None
        self.thought_elapsed_s: int = 0
        self.in_code = False
        self.code_lang = ""
        self.line_buf = ""
        self.table_buf: list[str] = []
        self.in_table = False

    def record_thought(self, delta: str) -> str:
        if self.thought_started_at is None:
            self.thought_started_at = time.monotonic()
        self.thought_buf += delta
        seen: set[str] = set()
        steps: list[str] = []
        for raw_ln in self.thought_buf.splitlines():
            ln = raw_ln.strip()
            if not ln or re.match(r"^thinking(\s+it\s+through)?\.{0,3}$", ln, re.IGNORECASE):
                continue
            if ln not in seen:
                seen.add(ln)
                steps.append(ln)
        self.thought_steps = steps
        return steps[-1] if steps else ""

    def emit_thought_expanded(self, delta: str) -> None:
        if not self.in_thought:
            sys.stdout.write("\033[1;38;2;66;133;244m✦\033[0m \033[1;38;2;148;163;184mThinking\033[0m\n")
            sys.stdout.flush()
            self.in_thought = True
            self.thought_line_start = True
        for ch in delta:
            if self.thought_line_start:
                sys.stdout.write("\033[38;2;71;85;105m│ \033[0m\033[3;38;2;148;163;184m")
                self.thought_line_start = False
            sys.stdout.write(ch)
            sys.stdout.flush()
            if ch == "\n":
                sys.stdout.write("\033[0m")
                self.thought_line_start = True
            else:
                time.sleep(0.004)
        sys.stdout.write("\033[0m")
        sys.stdout.flush()

    def finalize_collapsed_thought_summary(self) -> None:
        if not self.thought_steps or self.expand_thoughts:
            return
        if self.thought_started_at is not None and self.thought_elapsed_s == 0:
            self.thought_elapsed_s = max(1, int(time.monotonic() - self.thought_started_at))
        sys.stdout.write(
            f"\033[38;2;96;165;250m✦\033[0m \033[3;38;2;100;116;139mThought for {self.thought_elapsed_s}s · "
            f"{len(self.thought_steps)} steps ({t('cli.trace.hint_expand')})\033[0m\n\n"
        )
        sys.stdout.flush()

    def _finish_thought_if_open(self) -> None:
        if self.in_thought:
            if not self.thought_line_start:
                sys.stdout.write("\033[0m\n")
            sys.stdout.write("\n")
            sys.stdout.flush()
            self.in_thought = False
            self.thought_line_start = True

    def _flush_table_buf(self) -> None:
        if not self.table_buf:
            return
        buffered, was_table = self.table_buf, self.in_table
        self.table_buf, self.in_table = [], False
        if was_table and len(buffered) >= 2:
            for rendered in _render_markdown_table_ansi(buffered):
                sys.stdout.write(rendered + "\n")
            sys.stdout.flush()
        else:
            for ln in buffered:
                _emit_typewriter(_style_inline_markdown(ln) + "\n")

    def _emit_complete_line(self, line: str) -> None:
        stripped = line.strip()
        if stripped.startswith("```"):
            self._flush_table_buf()
            if not self.in_code:
                self.in_code = True
                self.code_lang = stripped[3:].strip()
                label = self.code_lang or "code"
                bar = "─" * max(8, 36 - len(label))
                sys.stdout.write(f"\033[38;2;71;85;105m╭─ \033[38;2;125;211;252m{label}\033[38;2;71;85;105m {bar}\033[0m\n")
            else:
                self.in_code, self.code_lang = False, ""
                sys.stdout.write("\033[38;2;71;85;105m╰" + "─" * 40 + "\033[0m\n")
            sys.stdout.flush()
            return
        if self.in_code:
            sys.stdout.write(_highlight_code_line(line, self.code_lang))
            sys.stdout.flush()
            return
        if self.in_table:
            if _is_table_candidate_line(line):
                self.table_buf.append(line)
                return
            self._flush_table_buf()
        if self.table_buf:
            if _is_table_separator_line(line):
                self.table_buf.append(line)
                self.in_table = True
                return
            self._flush_table_buf()
        if _is_table_candidate_line(line):
            self.table_buf.append(line)
            return
        _emit_typewriter(_style_inline_markdown(line) + "\n")

    def emit_answer(self, delta: str) -> None:
        self._finish_thought_if_open()
        self.line_buf += delta
        while "\n" in self.line_buf:
            line, self.line_buf = self.line_buf.split("\n", 1)
            self._emit_complete_line(line)

    def flush(self) -> None:
        if self.line_buf:
            trailing, self.line_buf = self.line_buf, ""
            if self.in_code:
                sys.stdout.write(_highlight_code_line(trailing, self.code_lang))
                sys.stdout.write("\033[38;2;71;85;105m╰" + "─" * 40 + "\033[0m\n")
                self.in_code = False
            else:
                self._emit_complete_line(trailing)
            sys.stdout.flush()
        self._flush_table_buf()
        if self.in_thought:
            self._finish_thought_if_open()


def _render_answer_lines_ansi(answer_md: str) -> list[str]:
    out: list[str] = []
    in_code, code_lang = False, ""
    table_buf: list[str] = []
    in_table = False

    def flush_table() -> None:
        nonlocal table_buf, in_table
        if not table_buf:
            return
        if in_table and len(table_buf) >= 2:
            out.extend(_render_markdown_table_ansi(table_buf))
        else:
            out.extend(_style_inline_markdown(ln) for ln in table_buf)
        table_buf, in_table = [], False

    for line in answer_md.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            flush_table()
            if not in_code:
                in_code, code_lang = True, stripped[3:].strip()
                label = code_lang or "code"
                bar = "─" * max(8, 36 - len(label))
                out.append(f"\033[38;2;71;85;105m╭─ \033[38;2;125;211;252m{label}\033[38;2;71;85;105m {bar}\033[0m")
            else:
                in_code, code_lang = False, ""
                out.append("\033[38;2;71;85;105m╰" + "─" * 40 + "\033[0m")
            continue
        if in_code:
            out.append(_highlight_code_line(line, code_lang).rstrip("\r\n"))
            continue
        if in_table:
            if _is_table_candidate_line(line):
                table_buf.append(line)
                continue
            flush_table()
        if table_buf:
            if _is_table_separator_line(line):
                table_buf.append(line)
                in_table = True
                continue
            flush_table()
        if _is_table_candidate_line(line):
            table_buf.append(line)
            continue
        out.append(_style_inline_markdown(line))
    flush_table()
    if in_code:
        out.append("\033[38;2;71;85;105m╰" + "─" * 40 + "\033[0m")
    return out
