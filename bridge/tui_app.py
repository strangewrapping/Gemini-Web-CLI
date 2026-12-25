"""Backward-compatible facade for the modular full-screen TUI (bridge.tui)."""

from bridge.tui.app import TuiSession, run_fullscreen_tui
from bridge.tui.transcript import TranscriptControl

__all__ = ["TranscriptControl", "TuiSession", "run_fullscreen_tui"]
