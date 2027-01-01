"""Full-screen TUI layout assembly and entry point."""

from __future__ import annotations

import sys
import threading
from typing import Any, Callable, Optional, Tuple

import httpx
from prompt_toolkit.application import Application
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.filters import Condition
from prompt_toolkit.history import FileHistory
from prompt_toolkit.layout import ConditionalContainer, Dimension, Float, FloatContainer, HSplit, Layout, VSplit, Window
from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl
from prompt_toolkit.layout.menus import CompletionsMenu
from prompt_toolkit.lexers import Lexer
from prompt_toolkit.mouse_events import MouseButton, MouseEvent, MouseEventType
from prompt_toolkit.output.color_depth import ColorDepth
from prompt_toolkit.styles import DynamicStyle
from prompt_toolkit.widgets import Frame

from .bars import build_approval_bar, build_status_bar, build_trace_overlay_text, build_workspace_bar, create_pt_style_factory
from .keybindings import build_keybindings
from .poller import start_background_threads
from .session import TuiSession

__all__ = ["TuiSession", "run_fullscreen_tui", "_ComposerBufferControl"]


class _PasteChipLexer(Lexer):
    """Highlight live bound [Image #N] / [File #N] / [Pasted text #N] chips inside the composer."""

    def __init__(self, sess: TuiSession) -> None:
        self._sess = sess

    def lex_document(self, document):
        lines = document.lines
        registry = self._sess.paste.registry
        chip_style = f"bold {self._sess.cli_mod.theme_colors()['cyan']}"

        def get_line(lineno: int):
            line = lines[lineno] if 0 <= lineno < len(lines) else ""
            if not line or not registry or "[" not in line:
                return [("", line)]
            out = []
            pos = 0
            n = len(line)
            while pos < n:
                idx = line.find("[", pos)
                if idx == -1:
                    out.append(("", line[pos:]))
                    break
                if idx > pos:
                    out.append(("", line[pos:idx]))
                end = line.find("]", idx + 1)
                if end != -1:
                    cand = line[idx : end + 1]
                    if cand in registry:
                        out.append((chip_style, cand))
                        pos = end + 1
                        continue
                out.append(("", "["))
                pos = idx + 1
            return out or [("", line)]

        return get_line


class _ComposerBufferControl(BufferControl):
    """BufferControl that also pastes screenshots/files/text on right-click inside the input box."""

    def __init__(self, *args: Any, on_right_click: Optional[Callable[[], None]] = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._on_right_click = on_right_click

    def mouse_handler(self, mouse_event: MouseEvent):
        if mouse_event.event_type == MouseEventType.MOUSE_UP and mouse_event.button == MouseButton.RIGHT:
            if callable(self._on_right_click):
                self._on_right_click()
            return None
        return super().mouse_handler(mouse_event)


def run_fullscreen_tui(cli_mod: Any, client: httpx.Client, base_url: str, token: str) -> Tuple[int, bool]:
    """Run the full-screen Claude-Code-style TUI. Returns (exit_code, switch_to_classic)."""
    cli_mod.install_windows_close_hook()
    cli_mod.HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)

    sess = TuiSession(cli_mod, client, base_url, token)
    input_buffer = Buffer(
        name="composer",
        history=FileHistory(str(cli_mod.HISTORY_PATH)),
        completer=sess.slash_completer,
        complete_while_typing=True,
        multiline=True,
    )
    sess.input_buffer = input_buffer

    def _auto_select_first(buf: Buffer) -> None:
        cs = buf.complete_state
        if cs and cs.completions and cs.complete_index is None:
            cs.go_to_index(0)

    input_buffer.on_completions_changed += _auto_select_first

    prompt_prefix = Window(width=2, content=FormattedTextControl(lambda: [("class:prompt", "❯ ")]), dont_extend_height=True)
    composer_input = Window(
        content=_ComposerBufferControl(
            buffer=input_buffer,
            lexer=_PasteChipLexer(sess),
            focus_on_click=True,
            on_right_click=lambda: sess.paste.paste_into_composer(input_buffer),
        ),
        height=Dimension(min=1, max=6),
        dont_extend_height=True,
        wrap_lines=True,
    )
    body = HSplit([
        Window(content=sess.transcript, wrap_lines=False, always_hide_cursor=True),
        ConditionalContainer(
            content=Window(height=5, content=FormattedTextControl(lambda: build_approval_bar(sess)), dont_extend_height=True),
            filter=Condition(lambda: bool(sess.pending_approval.get("active"))),
        ),
        Window(height=1, content=FormattedTextControl(lambda: build_workspace_bar(sess))),
        Window(height=1, char="─", style="class:rule"),
        VSplit([prompt_prefix, composer_input]),
        Window(height=1, char="─", style="class:rule"),
        Window(height=1, content=FormattedTextControl(lambda: build_status_bar(sess)), style="class:statusbar"),
    ])
    trace_overlay = ConditionalContainer(
        content=Frame(
            body=Window(content=FormattedTextControl(lambda: build_trace_overlay_text(sess)), wrap_lines=True, style="class:overlay"),
            title="Thinking Trajectory",
            style="class:overlay-frame",
        ),
        filter=Condition(lambda: sess.trace_overlay_open),
    )
    root_container = FloatContainer(
        content=body,
        floats=[
            Float(xcursor=True, ycursor=True, content=CompletionsMenu(max_height=10, scroll_offset=1)),
            Float(left=4, right=4, top=2, bottom=5, content=trace_overlay),
        ],
    )

    app: Application[int] = Application(
        layout=Layout(root_container, focused_element=composer_input),
        key_bindings=build_keybindings(sess),
        style=DynamicStyle(create_pt_style_factory(cli_mod)),
        full_screen=True,
        mouse_support=True,
        color_depth=ColorDepth.TRUE_COLOR,
        enable_page_navigation_bindings=False,
    )
    # Use 1002h (button-drag) instead of 1003h (hover) so mouse hover never floods events or flickers.
    out_vt = getattr(app.output, "vt100_output", app.output)
    if hasattr(out_vt, "write_raw") and hasattr(out_vt, "enable_mouse_support"):
        out_vt.enable_mouse_support = lambda: out_vt.write_raw("\x1b[?1000h\x1b[?1002h\x1b[?1015h\x1b[?1006h")
        out_vt.disable_mouse_support = lambda: out_vt.write_raw("\x1b[?1000l\x1b[?1002l\x1b[?1015l\x1b[?1006l\x1b[?1003l")

    sess.app = app
    try:
        sys.stdout.write("\x1b]0;Gemini Web Bridge CLI\x07")
        sys.stdout.flush()
    except Exception:
        pass
    sess.emit_banner()

    stop_ev = threading.Event()
    start_background_threads(sess, stop_ev)
    try:
        rc = app.run() or 0
    finally:
        stop_ev.set()

    if sess.should_shutdown_on_exit:
        cli_mod.shutdown_all_processes()
    return int(rc), sess.switch_to_classic
