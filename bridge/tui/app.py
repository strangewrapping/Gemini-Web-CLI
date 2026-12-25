"""Full-screen TUI layout assembly and entry point."""

from __future__ import annotations

import threading
from typing import Any, Tuple

import httpx
from prompt_toolkit.application import Application
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.filters import Condition
from prompt_toolkit.history import FileHistory
from prompt_toolkit.layout import ConditionalContainer, Dimension, Float, FloatContainer, HSplit, Layout, VSplit, Window
from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl
from prompt_toolkit.layout.menus import CompletionsMenu
from prompt_toolkit.output.color_depth import ColorDepth
from prompt_toolkit.styles import DynamicStyle
from prompt_toolkit.widgets import Frame

from .bars import build_approval_bar, build_status_bar, build_trace_overlay_text, build_workspace_bar, create_pt_style_factory
from .keybindings import build_keybindings
from .poller import start_background_threads
from .session import TuiSession

__all__ = ["TuiSession", "run_fullscreen_tui"]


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
        content=BufferControl(buffer=input_buffer, focus_on_click=True),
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
