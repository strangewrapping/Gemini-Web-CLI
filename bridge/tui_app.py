"""Full-screen flicker-free TUI for Gemini Web Bridge CLI (Claude Code / Codex architecture).

Uses prompt_toolkit's full-screen Application + HSplit + FloatContainer layout so:
  - The scrollable conversation transcript fills the top viewport (mouse wheel + PgUp/PgDn)
  - Live Thinking/Tool activity docks cleanly right above the composer without breaking scrollback
  - The framed multi-line `❯ ` composer + live status bar stay permanently pinned at the bottom
  - The `/` slash-command autocomplete popup floats upward right above the cursor
  - Ctrl+T opens an in-app floating Thinking Trajectory viewer (←/→ switch turns, Esc closes)
"""

from __future__ import annotations

import codecs
import ctypes
import io
import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import time
import uuid
import zlib
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx
from prompt_toolkit.application import Application
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.completion import CompleteEvent
from prompt_toolkit.data_structures import Point
from prompt_toolkit.document import Document
from prompt_toolkit.filters import Condition
from prompt_toolkit.formatted_text import ANSI, StyleAndTextTuples, to_formatted_text
from prompt_toolkit.history import FileHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.keys import Keys
from prompt_toolkit.layout import (
    ConditionalContainer,
    Dimension,
    Float,
    FloatContainer,
    HSplit,
    Layout,
    VSplit,
    Window,
)
from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl, UIContent, UIControl
from prompt_toolkit.layout.menus import CompletionsMenu
from prompt_toolkit.mouse_events import MouseButton, MouseEvent, MouseEventType
from prompt_toolkit.output.color_depth import ColorDepth
from prompt_toolkit.styles import DynamicStyle, Style as PTStyle
from prompt_toolkit.utils import get_cwidth
from prompt_toolkit.widgets import Frame
from rich.console import Console

from bridge.features import (
    APP_VERSION,
    FeatureRouter,
    MIN_EXTENSION_VERSION,
    is_extension_outdated,
    read_cached_update_status,
    start_background_update_check,
)
from bridge.gemini_sse import estimate_tokens
from bridge.i18n import available_languages, get_language, set_language, t
from bridge.media_store import EXT_TO_MIME, classify_media_kind

_OSC_STRIP_RE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")

CF_BITMAP = 2
CF_DIB = 8
CF_UNICODETEXT = 13
CF_HDROP = 15
CF_DIBV5 = 17
GMEM_MOVEABLE = 0x0002

_SUPPORTED_PASTE_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
_SUPPORTED_PASTE_FILE_EXTS = set(EXT_TO_MIME.keys())
_EXT_TO_IMAGE_MIME = dict(EXT_TO_MIME)


def _clipboard_set(text: str) -> bool:
    """Copy Unicode text to Windows clipboard via 64-bit-safe Win32 API (zero console flash)."""
    if not text:
        return False
    if os.name == "nt":
        try:
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            user32.OpenClipboard.argtypes = [ctypes.c_void_p]
            user32.OpenClipboard.restype = ctypes.c_int
            user32.EmptyClipboard.argtypes = []
            user32.EmptyClipboard.restype = ctypes.c_int
            user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
            user32.SetClipboardData.restype = ctypes.c_void_p
            user32.CloseClipboard.argtypes = []
            user32.CloseClipboard.restype = ctypes.c_int
            kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
            kernel32.GlobalAlloc.restype = ctypes.c_void_p
            kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
            kernel32.GlobalLock.restype = ctypes.c_void_p
            kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
            kernel32.GlobalUnlock.restype = ctypes.c_int
            kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
            kernel32.GlobalFree.restype = ctypes.c_void_p

            raw = (text.replace("\r\n", "\n").replace("\n", "\r\n") + "\x00").encode("utf-16-le")
            for _ in range(5):
                if user32.OpenClipboard(None):
                    break
                time.sleep(0.02)
            else:
                return False
            try:
                user32.EmptyClipboard()
                h_mem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(raw))
                if not h_mem:
                    return False
                ptr = kernel32.GlobalLock(h_mem)
                if not ptr:
                    kernel32.GlobalFree(h_mem)
                    return False
                ctypes.memmove(ptr, raw, len(raw))
                kernel32.GlobalUnlock(h_mem)
                if not user32.SetClipboardData(CF_UNICODETEXT, h_mem):
                    kernel32.GlobalFree(h_mem)
                    return False
                return True
            finally:
                user32.CloseClipboard()
        except Exception:
            pass
    try:
        subprocess.run(["clip.exe"], input=text.encode("utf-8"), check=True)
        return True
    except Exception:
        return False


def _clipboard_get() -> str:
    """Read Unicode text from Windows clipboard via 64-bit-safe Win32 API."""
    if os.name == "nt":
        try:
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            user32.OpenClipboard.argtypes = [ctypes.c_void_p]
            user32.OpenClipboard.restype = ctypes.c_int
            user32.GetClipboardData.argtypes = [ctypes.c_uint]
            user32.GetClipboardData.restype = ctypes.c_void_p
            user32.CloseClipboard.argtypes = []
            user32.CloseClipboard.restype = ctypes.c_int
            kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
            kernel32.GlobalLock.restype = ctypes.c_void_p
            kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
            kernel32.GlobalUnlock.restype = ctypes.c_int

            if not user32.OpenClipboard(None):
                return ""
            try:
                handle = user32.GetClipboardData(CF_UNICODETEXT)
                if not handle:
                    return ""
                ptr = kernel32.GlobalLock(handle)
                if not ptr:
                    return ""
                try:
                    return ctypes.wstring_at(ptr).replace("\r\n", "\n").replace("\r", "\n")
                finally:
                    kernel32.GlobalUnlock(handle)
            finally:
                user32.CloseClipboard()
        except Exception:
            return ""
    return ""


def _png_chunk(tag: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)


def _dib_to_png(dib: bytes) -> Optional[bytes]:
    """Convert uncompressed 24-bit/32-bit Windows CF_DIB/CF_DIBV5 bytes into a valid PNG in pure Python."""
    if not dib or len(dib) < 40:
        return None
    bi_size, width, height, _planes, bpp, compression = struct.unpack_from("<IiiHHI", dib, 0)
    if width <= 0 or height == 0 or width > 16384 or abs(height) > 16384:
        return None
    if bpp not in (24, 32) or compression not in (0, 3):
        return None

    abs_h = abs(height)
    top_down = height < 0
    clr_used = struct.unpack_from("<I", dib, 32)[0] if bi_size >= 40 else 0
    extra_masks = 12 if (bi_size == 40 and compression == 3) else 0
    px_offset = bi_size + extra_masks + clr_used * 4

    stride = width * 4 if bpp == 32 else ((width * 3 + 3) // 4) * 4
    if px_offset + stride * abs_h > len(dib):
        return None

    rows: List[bytes] = []
    y_iter = range(abs_h) if top_down else range(abs_h - 1, -1, -1)
    if bpp == 32:
        for y in y_iter:
            start = px_offset + y * stride
            src = dib[start : start + width * 4]
            row = bytearray(1 + width * 3)
            row[1::3] = src[2::4]  # R
            row[2::3] = src[1::4]  # G
            row[3::3] = src[0::4]  # B
            rows.append(bytes(row))
    else:
        row_bytes_len = width * 3
        for y in y_iter:
            start = px_offset + y * stride
            src = dib[start : start + row_bytes_len]
            row = bytearray(1 + row_bytes_len)
            row[1::3] = src[2::3]  # R
            row[2::3] = src[1::3]  # G
            row[3::3] = src[0::3]  # B
            rows.append(bytes(row))

    ihdr = struct.pack(">IIBBBBB", width, abs_h, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"".join(rows), level=6)
    return b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b"")


def _clipboard_get_image_bytes() -> Optional[Tuple[bytes, str, str]]:
    """Read an image or copied file (PDF/DOCX/TXT/Image/Video) from the Windows clipboard.

    Returns (raw_bytes, ext, filename) or None if no supported file/image is present.
    """
    if os.name != "nt":
        return None
    stamp = time.strftime("%Y%m%d_%H%M%S")
    rand = uuid.uuid4().hex[:6]
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        shell32 = ctypes.windll.shell32

        user32.OpenClipboard.argtypes = [ctypes.c_void_p]
        user32.OpenClipboard.restype = ctypes.c_int
        user32.CloseClipboard.argtypes = []
        user32.CloseClipboard.restype = ctypes.c_int
        user32.IsClipboardFormatAvailable.argtypes = [ctypes.c_uint]
        user32.IsClipboardFormatAvailable.restype = ctypes.c_int
        user32.RegisterClipboardFormatW.argtypes = [ctypes.c_wchar_p]
        user32.RegisterClipboardFormatW.restype = ctypes.c_uint
        user32.GetClipboardData.argtypes = [ctypes.c_uint]
        user32.GetClipboardData.restype = ctypes.c_void_p
        kernel32.GlobalSize.argtypes = [ctypes.c_void_p]
        kernel32.GlobalSize.restype = ctypes.c_size_t
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalUnlock.restype = ctypes.c_int
        shell32.DragQueryFileW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_uint]
        shell32.DragQueryFileW.restype = ctypes.c_uint

        cf_png = user32.RegisterClipboardFormatW("PNG")
        has_hdrop = bool(user32.IsClipboardFormatAvailable(CF_HDROP))
        has_png = bool(cf_png and user32.IsClipboardFormatAvailable(cf_png))
        has_dibv5 = bool(user32.IsClipboardFormatAvailable(CF_DIBV5))
        has_dib = bool(user32.IsClipboardFormatAvailable(CF_DIB))
        has_bmp = bool(user32.IsClipboardFormatAvailable(CF_BITMAP))

        if not (has_hdrop or has_png or has_dibv5 or has_dib or has_bmp):
            return None

        if not user32.OpenClipboard(None):
            return None
        try:
            # 1) Copied file from File Explorer (CF_HDROP: PDF, DOCX, TXT, Image, Video, etc.)
            if has_hdrop:
                hdrop = user32.GetClipboardData(CF_HDROP)
                if hdrop:
                    cnt = shell32.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0)
                    if cnt >= 1:
                        buf = ctypes.create_unicode_buffer(1024)
                        if shell32.DragQueryFileW(hdrop, 0, buf, 1024):
                            p = Path(buf.value)
                            ext = p.suffix.lower()
                            if p.is_file() and ext in _SUPPORTED_PASTE_FILE_EXTS:
                                return p.read_bytes(), ext, p.name

            # 2) Direct PNG format on clipboard
            if has_png:
                h = user32.GetClipboardData(cf_png)
                if h:
                    sz = kernel32.GlobalSize(h)
                    ptr = kernel32.GlobalLock(h)
                    if ptr and sz > 8:
                        try:
                            raw = ctypes.string_at(ptr, sz)
                            if raw.startswith(b"\x89PNG\r\n\x1a\n"):
                                return raw, ".png", f"clip_{stamp}_{rand}.png"
                        finally:
                            kernel32.GlobalUnlock(h)

            # 3) CF_DIBV5 / CF_DIB screenshot bitmap -> pure-Python PNG
            for fmt in ((CF_DIBV5, CF_DIB) if has_dibv5 else (CF_DIB,)):
                if not user32.IsClipboardFormatAvailable(fmt):
                    continue
                h = user32.GetClipboardData(fmt)
                if not h:
                    continue
                sz = kernel32.GlobalSize(h)
                ptr = kernel32.GlobalLock(h)
                if ptr and sz >= 40:
                    try:
                        dib = ctypes.string_at(ptr, sz)
                    finally:
                        kernel32.GlobalUnlock(h)
                    png_bytes = _dib_to_png(dib)
                    if png_bytes:
                        return png_bytes, ".png", f"clip_{stamp}_{rand}.png"
        finally:
            user32.CloseClipboard()

        # 4) Fallback via hidden PowerShell WinForms Clipboard.GetImage() (for exotic/compressed bitmaps)
        if has_bmp:
            tmp_png = Path(tempfile.gettempdir()) / f"gwb_clip_{stamp}_{rand}.png"
            try:
                ps_cmd = (
                    "Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
                    "$img = [System.Windows.Forms.Clipboard]::GetImage(); "
                    f"if ($img) {{ $img.Save('{str(tmp_png)}', [System.Drawing.Imaging.ImageFormat]::Png); $img.Dispose() }}"
                )
                subprocess.run(
                    ["powershell", "-NoProfile", "-STA", "-Command", ps_cmd],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if tmp_png.is_file() and tmp_png.stat().st_size > 0:
                    return tmp_png.read_bytes(), ".png", f"clip_{stamp}_{rand}.png"
            finally:
                try:
                    tmp_png.unlink(missing_ok=True)
                except Exception:
                    pass
    except Exception:
        return None
    return None


def _format_think_badge(raw: str) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    head = s.split("—")[0].strip().lower()
    if get_language() == "en":
        en_map = {
            "low": "Low", "低": "Low",
            "medium": "Med", "med": "Med", "中": "Med",
            "high": "High", "高": "High",
            "max": "Max", "最高": "Max",
            "minimal": "Min", "极简": "Min",
            "auto": "Auto", "自动": "Auto",
        }
        return en_map.get(head, s.split("—")[0].strip())
    mapping = {
        "low": "低", "低": "低",
        "medium": "中", "med": "中", "中": "中",
        "high": "高", "高": "高",
        "max": "最高", "最高": "最高",
        "minimal": "极简", "极简": "极简",
        "auto": "自动", "自动": "自动",
    }
    return mapping.get(head, s.split("—")[0].strip())


def _sanitize_ansi_for_pt(raw: str) -> str:
    """Strip OSC sequences (e.g. OSC 8 hyperlinks) while keeping all SGR true-color escapes."""
    if "\x1b]" in raw:
        raw = _OSC_STRIP_RE.sub("", raw)
    return raw.replace("\r", "")


def _wrap_fragments(frags: StyleAndTextTuples, width: int) -> List[StyleAndTextTuples]:
    """Wrap a single logical line of (style, text) fragments to exact display width (CJK-safe)."""
    if width <= 1:
        return [frags or [("", "")]]
    if not frags:
        return [[("", "")]]

    rows: List[StyleAndTextTuples] = []
    cur: StyleAndTextTuples = []
    cur_w = 0

    for item in frags:
        style = item[0]
        text = item[1]
        if not text:
            continue
        buf_chars: List[str] = []
        for ch in text:
            if ch == "\n":
                if buf_chars:
                    cur.append((style, "".join(buf_chars)))
                    buf_chars = []
                rows.append(cur if cur else [("", "")])
                cur = []
                cur_w = 0
                continue
            cw = max(0, get_cwidth(ch))
            if cur_w + cw > width and (cur or buf_chars):
                if buf_chars:
                    cur.append((style, "".join(buf_chars)))
                    buf_chars = []
                rows.append(cur)
                cur = []
                cur_w = 0
            buf_chars.append(ch)
            cur_w += cw
        if buf_chars:
            cur.append((style, "".join(buf_chars)))

    if cur or not rows:
        rows.append(cur if cur else [("", "")])
    return rows


_LIGHT_TO_DARK_FG: Dict[str, str] = {
    "#09090b": "#f8fafc",
    "#111827": "#f8fafc",
    "#18181b": "#f1f5f9",
    "#27272a": "#cbd5e1",
    "#3f3f46": "#e2e8f0",
    "#52525b": "#cbd5e1",
    "#64646e": "#94a3b8",
    "#71717a": "#94a3b8",
    "#a1a1aa": "#64748b",
    "#cbc8be": "#3f3f60",
    "#c5c0b5": "#3f4466",
    "#1e3a8a": "#93c5fd",
    "#1e40af": "#7dd3fc",
    "#2563eb": "#38bdf8",
    "#047857": "#4ade80",
    "#be185d": "#f472b6",
    "#db2777": "#f472b6",
    "#ff2e88": "#f472b6",
    "#7c3aed": "#c084fc",
    "#b45309": "#fbbf24",
}

_DARK_TO_LIGHT_FG: Dict[str, str] = {
    "#f8fafc": "#111827",
    "#f1f5f9": "#18181b",
    "#e2e8f0": "#27272a",
    "#cbd5e1": "#27272a",
    "#94a3b8": "#64646e",
    "#64748b": "#71717a",
    "#3f3f60": "#cbc8be",
    "#3f4466": "#c5c0b5",
    "#93c5fd": "#1e3a8a",
    "#7dd3fc": "#1e40af",
    "#38bdf8": "#2563eb",
    "#60a5fa": "#2563eb",
    "#4ade80": "#047857",
    "#f472b6": "#be185d",
    "#c084fc": "#7c3aed",
    "#a855f7": "#7c3aed",
    "#a5b4fc": "#52525b",
    "#fbbf24": "#b45309",
}

_LIGHT_TO_DARK_BG: Dict[str, str] = {
    "#efece4": "#111426",
    "#ebe7dc": "#182036",
    "#f6f4ee": "#090b14",
    "#dcfce7": "#0c2920",
    "#fef08a": "#241f4a",
}

_DARK_TO_LIGHT_BG: Dict[str, str] = {
    "#111426": "#efece4",
    "#182036": "#ebe7dc",
    "#1c2138": "#ebe7dc",
    "#090b14": "#f6f4ee",
    "#0c2920": "#dcfce7",
    "#241f4a": "#fef08a",
}


def _hex_luma(hex_col: str) -> float:
    try:
        r = int(hex_col[1:3], 16) / 255.0
        g = int(hex_col[3:5], 16) / 255.0
        b = int(hex_col[5:7], 16) / 255.0
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    except Exception:
        return 0.5


def _remap_hex_color(hex_col: str, *, is_bg: bool, target_theme: str) -> str:
    low = hex_col.lower()
    if target_theme == "dark":
        mapped = (_LIGHT_TO_DARK_BG if is_bg else _LIGHT_TO_DARK_FG).get(low)
        if mapped:
            return mapped
        lum = _hex_luma(low)
        if is_bg and lum > 0.50:
            return "#111426"
        if not is_bg and lum < 0.30:
            r = int(low[1:3], 16)
            g = int(low[3:5], 16)
            b = int(low[5:7], 16)
            # Lift dark text proportionally to high-contrast light tint
            return f"#{min(255, 255 - r // 2):02x}{min(255, 255 - g // 2):02x}{min(255, 255 - b // 2):02x}"
        return low
    mapped = (_DARK_TO_LIGHT_BG if is_bg else _DARK_TO_LIGHT_FG).get(low)
    if mapped:
        return mapped
    lum = _hex_luma(low)
    if is_bg and lum < 0.25:
        return "#efece4"
    if not is_bg and lum > 0.68:
        r = int(low[1:3], 16)
        g = int(low[3:5], 16)
        b = int(low[5:7], 16)
        return f"#{max(0, r // 4):02x}{max(0, g // 4):02x}{max(0, b // 4):02x}"
    return low


def _retheme_pt_style_str(style_str: str, target_theme: str) -> str:
    if not style_str or "#" not in style_str:
        return style_str
    parts = style_str.split()
    changed = False
    for idx, tok in enumerate(parts):
        if tok.startswith("bg:#") and len(tok) == 10:
            nxt = "bg:" + _remap_hex_color(tok[3:], is_bg=True, target_theme=target_theme)
            if nxt != tok:
                parts[idx] = nxt
                changed = True
        elif tok.startswith("fg:#") and len(tok) == 10:
            nxt = "fg:" + _remap_hex_color(tok[3:], is_bg=False, target_theme=target_theme)
            if nxt != tok:
                parts[idx] = nxt
                changed = True
        elif tok.startswith("#") and len(tok) == 7:
            nxt = _remap_hex_color(tok, is_bg=False, target_theme=target_theme)
            if nxt != tok:
                parts[idx] = nxt
                changed = True
    return " ".join(parts) if changed else style_str


class TranscriptControl(UIControl):
    """Thread-safe, O(visible_height) scrollable ANSI/Rich transcript pane with CJK-exact drag selection & collapsible blocks."""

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
        """Instantly adapt all existing transcript lines and code cards to Dark or Light mode."""
        t_key = "light" if str(target_theme).lower() == "light" else "dark"
        with self._lock:
            new_logical: List[StyleAndTextTuples] = []
            for l_idx, frags in enumerate(self._logical_lines):
                bid = self._logical_blocks[l_idx] if l_idx < len(self._logical_blocks) else None
                if bid and bid.startswith("code_"):
                    new_logical.append(frags)
                else:
                    new_logical.append([(_retheme_pt_style_str(st, t_key), txt) for st, txt in frags])
            self._logical_lines = new_logical
            self._logical_full_bg = [
                (_retheme_pt_style_str(fbg, t_key) if fbg else None) for fbg in self._logical_full_bg
            ]
            if self._live_line is not None:
                self._live_line = [(_retheme_pt_style_str(st, t_key), txt) for st, txt in self._live_line]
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
        clean = _sanitize_ansi_for_pt(ansi_text)
        raw_lines = clean.split("\n")
        parsed = [to_formatted_text(ANSI(ln)) if ln else [("", "")] for ln in raw_lines]
        with self._lock:
            first_idx = len(self._logical_lines)
            for frags in parsed:
                l_idx = len(self._logical_lines)
                self._logical_lines.append(frags)
                self._logical_blocks.append(block_id)
                self._logical_full_bg.append(full_bg)
                if self._wrap_cache_width > 0:
                    w_rows = _wrap_fragments(frags, self._wrap_cache_width)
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
        """Insert or replace a tagged logical block in-place (keeps all sibling click targets aligned)."""
        parsed = [to_formatted_text(ANSI(_sanitize_ansi_for_pt(ln))) if ln else [("", "")] for ln in ansi_lines]
        with self._lock:
            start = -1
            end = -1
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
                        w_rows = _wrap_fragments(frags, self._wrap_cache_width)
                        self._wrapped_rows.extend(w_rows)
                        self._wrapped_row_to_logical.extend([start + offset] * len(w_rows))
                if rel_actions:
                    for rel_idx, acts in rel_actions.items():
                        self._line_actions[start + rel_idx] = list(acts)
                self._trim_history_locked()
            else:
                old_len = end - start
                new_len = len(parsed)
                delta = new_len - old_len
                self._logical_lines[start:end] = parsed
                self._logical_blocks[start:end] = [block_id] * new_len
                self._logical_full_bg[start:end] = [full_bg] * new_len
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

    def register_line_click(self, logical_idx: int, col_start: int, col_end: int, callback: Callable[[], None]) -> None:
        with self._lock:
            self._line_actions.setdefault(logical_idx, []).append((col_start, col_end, callback))

    def replace_logical_line(self, logical_idx: int, ansi_line: str) -> None:
        clean = _sanitize_ansi_for_pt(ansi_line)
        parsed = to_formatted_text(ANSI(clean)) if clean else [("", "")]
        with self._lock:
            if 0 <= logical_idx < len(self._logical_lines):
                self._logical_lines[logical_idx] = parsed
                self._wrap_cache_width = 0
        self._on_change()

    def set_live_partial(self, ansi_line: Optional[str]) -> None:
        if ansi_line is None:
            parsed = None
        else:
            clean = _sanitize_ansi_for_pt(ansi_line)
            parsed = to_formatted_text(ANSI(clean)) if clean else [("", "")]
        with self._lock:
            self._live_line = parsed
        self._on_change()

    def scroll_by(self, delta: int) -> None:
        with self._lock:
            total = self._total_rows_locked()
            max_top = max(0, total - self._last_height)
            if self._follow_bottom:
                self._scroll_top = max_top
            new_top = max(0, min(max_top, self._scroll_top + delta))
            self._scroll_top = new_top
            self._follow_bottom = new_top >= max_top
        self._on_change()

    def scroll_to_bottom(self) -> None:
        with self._lock:
            self._follow_bottom = True
        self._on_change()

    def scroll_to_top(self) -> None:
        with self._lock:
            self._follow_bottom = False
            self._scroll_top = 0
        self._on_change()

    def _rebuild_cache_if_needed(self, width: int) -> None:
        if self._wrap_cache_width == width:
            return
        wrapped: List[StyleAndTextTuples] = []
        row_map: List[int] = []
        for l_idx, frags in enumerate(self._logical_lines):
            w_rows = _wrap_fragments(frags, width)
            wrapped.extend(w_rows)
            row_map.extend([l_idx] * len(w_rows))
        self._wrapped_rows = wrapped
        self._wrapped_row_to_logical = row_map
        self._wrap_cache_width = width

    def _total_rows_locked(self) -> int:
        extra = 0
        if self._live_line is not None and self._wrap_cache_width > 0:
            extra = len(_wrap_fragments(self._live_line, self._wrap_cache_width))
        return len(self._wrapped_rows) + extra

    def _normalized_selection_locked(self) -> Optional[Tuple[Tuple[int, int], Tuple[int, int]]]:
        if not self._sel_anchor or not self._sel_end or self._sel_anchor == self._sel_end:
            return None
        return (self._sel_anchor, self._sel_end) if self._sel_anchor <= self._sel_end else (self._sel_end, self._sel_anchor)

    def _row_char_len_locked(self, row: StyleAndTextTuples) -> int:
        """Exact character count matching prompt_toolkit Window.mouse_handler() col index (CJK-safe!)."""
        return sum(len(txt) for _, txt in row)

    def _clamp_point_locked(self, abs_row: int, col: int, rows: List[StyleAndTextTuples]) -> Tuple[int, int]:
        if not rows:
            return (0, 0)
        if abs_row < 0:
            return (0, 0)
        if abs_row >= len(rows):
            last_r = len(rows) - 1
            return (last_r, max(0, self._row_char_len_locked(rows[last_r]) - 1))
        char_len = self._row_char_len_locked(rows[abs_row])
        max_col = max(0, char_len - 1)
        c = max(0, min(max_col, col))
        return (abs_row, c)

    def has_selection(self) -> bool:
        with self._lock:
            return self._normalized_selection_locked() is not None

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
            rows = list(self._wrapped_rows)
            if self._live_line is not None and self._wrap_cache_width > 0:
                rows.extend(_wrap_fragments(self._live_line, self._wrap_cache_width))
            return self._extract_selected_text_locked(rows)

    def tick_drag_autoscroll(self) -> bool:
        """Continuously auto-scroll up/down when holding mouse drag near top/bottom viewport edge."""
        scrolled = False
        with self._lock:
            if not self._dragging:
                return False
            rows = list(self._wrapped_rows)
            if self._live_line is not None and self._wrap_cache_width > 0:
                rows.extend(_wrap_fragments(self._live_line, self._wrap_cache_width))
            total = len(rows)
            max_top = max(0, total - self._last_height)
            if self._drag_view_y <= 1 and self._scroll_top > 0:
                self._scroll_top = max(0, self._scroll_top - 1)
                self._follow_bottom = False
                self._sel_end = self._clamp_point_locked(self._scroll_top + max(0, self._drag_view_y), self._drag_view_x, rows)
                scrolled = True
            elif self._drag_view_y >= max(1, self._last_height - 2) and self._scroll_top < max_top:
                self._scroll_top = min(max_top, self._scroll_top + 1)
                if self._scroll_top >= max_top:
                    self._follow_bottom = True
                self._sel_end = self._clamp_point_locked(self._scroll_top + self._drag_view_y, self._drag_view_x, rows)
                scrolled = True
        if scrolled:
            self._on_change()
        return scrolled

    def _extract_selected_text_locked(self, rows: List[StyleAndTextTuples]) -> str:
        sel = self._normalized_selection_locked()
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

    def _apply_selection_highlight(
        self, frags: StyleAndTextTuples, abs_row: int, sel: Tuple[Tuple[int, int], Tuple[int, int]]
    ) -> StyleAndTextTuples:
        (r0, c0), (r1, c1) = sel
        if abs_row < r0 or abs_row > r1:
            return frags
        col_start = c0 if abs_row == r0 else 0
        col_end = c1 if abs_row == r1 else 10**9
        sel_style = getattr(self, "_sel_style", "bg:#4c1d95 #ffffff")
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

    def create_content(self, width: int, height: int) -> UIContent:
        safe_w = max(20, width)
        safe_h = max(1, height)
        with self._lock:
            self._last_width = safe_w
            self._last_height = safe_h
            self._rebuild_cache_if_needed(safe_w)
            rows: List[StyleAndTextTuples] = list(self._wrapped_rows)
            if self._live_line is not None:
                rows.extend(_wrap_fragments(self._live_line, safe_w))

            total = len(rows)
            max_top = max(0, total - safe_h)
            if self._follow_bottom:
                self._scroll_top = max_top
            else:
                self._scroll_top = max(0, min(max_top, self._scroll_top))
                if self._scroll_top >= max_top:
                    self._follow_bottom = True

            start = self._scroll_top
            sel = self._normalized_selection_locked()
            visible: List[StyleAndTextTuples] = []
            for offset in range(min(safe_h, max(0, total - start))):
                abs_r = start + offset
                row_frags = rows[abs_r]
                # Dynamically stretch full-width highlighter rows to the LIVE terminal width (zero fullscreen gap!)
                if abs_r < len(self._wrapped_row_to_logical):
                    l_idx = self._wrapped_row_to_logical[abs_r]
                    fbg = self._logical_full_bg[l_idx] if l_idx < len(self._logical_full_bg) else None
                    if fbg:
                        row_w = sum(max(1, get_cwidth(ch)) for _, txt in row_frags for ch in txt)
                        if row_w < safe_w:
                            row_frags = list(row_frags) + [(fbg, " " * (safe_w - row_w))]
                if sel is not None:
                    row_frags = self._apply_selection_highlight(row_frags, abs_r, sel)
                # Never emit a 0-char row: prompt_toolkit's Window.mouse_handler() falls back to
                # Point(0, 0) whenever a row has no characters in rowcol_to_yx!
                if not any(txt for _, txt in row_frags):
                    row_frags = [("", " ")]
                visible.append(row_frags)
            # Pad to full viewport height with 1-space rows so dragging below the last line
            # maps to real row indices (>= len(rows)) instead of jumping to (0, 0).
            while len(visible) < safe_h:
                visible.append([("", " ")])

        def _get_line(idx: int) -> StyleAndTextTuples:
            if 0 <= idx < len(visible):
                return visible[idx]
            return [("", " ")]

        return UIContent(
            get_line=_get_line,
            line_count=len(visible),
            cursor_position=Point(0, 0),
            show_cursor=False,
        )

    def mouse_handler(self, mouse_event: MouseEvent):
        if mouse_event.event_type == MouseEventType.SCROLL_UP:
            self.scroll_by(-4)
            with self._lock:
                if self._dragging:
                    rows = list(self._wrapped_rows)
                    if self._live_line is not None and self._wrap_cache_width > 0:
                        rows.extend(_wrap_fragments(self._live_line, self._wrap_cache_width))
                    self._sel_end = self._clamp_point_locked(self._scroll_top + self._drag_view_y, self._drag_view_x, rows)
            self._on_change()
            return None
        if mouse_event.event_type == MouseEventType.SCROLL_DOWN:
            self.scroll_by(4)
            with self._lock:
                if self._dragging:
                    rows = list(self._wrapped_rows)
                    if self._live_line is not None and self._wrap_cache_width > 0:
                        rows.extend(_wrap_fragments(self._live_line, self._wrap_cache_width))
                    self._sel_end = self._clamp_point_locked(self._scroll_top + self._drag_view_y, self._drag_view_x, rows)
            self._on_change()
            return None
        if mouse_event.event_type == MouseEventType.MOUSE_DOWN and mouse_event.button == MouseButton.LEFT:
            with self._lock:
                rows = list(self._wrapped_rows)
                if self._live_line is not None and self._wrap_cache_width > 0:
                    rows.extend(_wrap_fragments(self._live_line, self._wrap_cache_width))
                self._drag_view_y = mouse_event.position.y
                self._drag_view_x = mouse_event.position.x
                pt = self._clamp_point_locked(self._scroll_top + mouse_event.position.y, mouse_event.position.x, rows)
                self._sel_anchor = pt
                self._sel_end = pt
                self._dragging = True
            self._on_change()
            return None
        if mouse_event.event_type == MouseEventType.MOUSE_MOVE:
            with self._lock:
                if not self._dragging:
                    # CRITICAL: return NotImplemented on hover so prompt_toolkit NEVER repaints on mouse move!
                    return NotImplemented
                if mouse_event.button != MouseButton.LEFT:
                    # Mouse button was released outside transcript window: stop dragging cleanly
                    self._dragging = False
                    return NotImplemented
                rows = list(self._wrapped_rows)
                if self._live_line is not None and self._wrap_cache_width > 0:
                    rows.extend(_wrap_fragments(self._live_line, self._wrap_cache_width))
                vy = mouse_event.position.y
                vx = mouse_event.position.x
                self._drag_view_y = vy
                self._drag_view_x = vx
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
                new_end = self._clamp_point_locked(self._scroll_top + vy, vx, rows)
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
                    rows = list(self._wrapped_rows)
                    if self._live_line is not None and self._wrap_cache_width > 0:
                        rows.extend(_wrap_fragments(self._live_line, self._wrap_cache_width))
                    click_abs_r = self._scroll_top + mouse_event.position.y
                    click_x = mouse_event.position.x
                    self._sel_end = self._clamp_point_locked(click_abs_r, click_x, rows)
                    # Plain click (no drag): check clickable icons/toggles and clear selection
                    if self._sel_anchor == self._sel_end:
                        self._sel_anchor = None
                        self._sel_end = None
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


class _TranscriptStreamWriter(io.TextIOBase):
    """Capture Rich Console true-color ANSI output directly into TranscriptControl."""

    def __init__(self, transcript: TranscriptControl) -> None:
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


_SGR_TOKEN_RE = re.compile(r"\x1b\[[0-9;]*m|.", re.DOTALL)


def _fit_ansi_to_width(ansi_str: str, target_cols: int, bg_sgr: str, base_fg_sgr: str = "") -> str:
    """Clip/pad an ANSI-colored line to exact terminal display columns while preserving card bg & base fg."""
    expanded = ansi_str.replace("\t", "    ")
    base_sgr = bg_sgr + base_fg_sgr
    # Re-apply card background + default foreground after any SGR reset inside Pygments output
    expanded = re.sub(r"\x1b\[(?:0|39;49;00|39;49;0)?m", f"\x1b[0m{base_sgr}", expanded)
    out: List[str] = [base_sgr]
    width = 0
    truncated = False
    for tok in _SGR_TOKEN_RE.findall(expanded):
        if tok.startswith("\x1b["):
            out.append(tok)
            continue
        cw = max(1, get_cwidth(tok))
        if width + cw > target_cols:
            if target_cols >= 2 and not truncated:
                # Replace last cell with ellipsis cleanly
                if width == target_cols:
                    # Drop last visible char
                    for idx in range(len(out) - 1, -1, -1):
                        if not out[idx].startswith("\x1b["):
                            last_ch = out.pop(idx)
                            width -= max(1, get_cwidth(last_ch))
                            break
                out.append("…")
                width += 1
                truncated = True
            break
        out.append(tok)
        width += cw
    if width < target_cols:
        out.append(" " * (target_cols - width))
    return "".join(out)


class _TuiMarkdownStreamer:
    """Line-buffered streaming Markdown + Antigravity-style framed collapsible code cards + Rich CJK tables."""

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
        content_w = inner_w - 2  # 1 space left padding + 1 space right padding inside │ ... │

        if is_light:
            b_fg = "\033[38;2;197;192;181m"       # soft warm stone border
            bg = "\033[48;2;239;236;228m"         # subtle warm card surface
            code_fg = "\033[38;2;24;24;27m"       # explicit ink fg so unstyled tokens stay crisp
            lbl_sgr = "\033[1;38;2;63;63;70m"
            meta_sgr = "\033[38;2;113;113;122m"
            icon_sgr = "\033[1;38;2;4;120;87m" if copied else "\033[38;2;82;82;91m"
            dots_sgr = "\033[1;38;2;24;24;27m"
            hint_sgr = "\033[38;2;113;113;122m"
        else:
            b_fg = "\033[38;2;63;68;102m"
            bg = "\033[48;2;17;20;38m"
            code_fg = "\033[38;2;226;232;240m"    # explicit light fg so unstyled tokens stay crisp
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
        # Exact character index of the copy icon inside hdr_row (matches prompt_toolkit col!)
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
            empty_body = _fit_ansi_to_width("", content_w, bg, code_fg)
            out_lines.append(f"{b_fg}│\033[0m{bg} {empty_body} \033[0m{b_fg}│\033[0m")
        else:
            for hline in show_lines:
                fitted = _fit_ansi_to_width(hline, content_w, bg, code_fg)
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
            if _clipboard_set(raw_code):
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
        if stripped.startswith("```"):
            self._flush_table()
            if not self.in_code:
                self.in_code = True
                self.code_lang = stripped[3:].strip()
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
            else:
                self._finalize_code_block()
            return

        if self.in_code:
            self._code_lines.append(line)
            hl = self._cli._highlight_code_raw(line, self.code_lang)
            self._code_hl_lines.append(hl)
            # Refresh live card on first 5 lines and every 3 lines after (smooth, zero flicker)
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

        # Give Markdown headings clear vertical separation so sections never mash together
        if re.match(r"^#{1,6}\s+", line) and not self._prev_blank:
            self._transcript.append_ansi_lines("")

        self._transcript.append_ansi_lines(self._cli._style_inline_markdown(line))
        self._prev_blank = (stripped == "")

    def feed(self, delta: str) -> None:
        self.line_buf += delta
        while "\n" in self.line_buf:
            line, self.line_buf = self.line_buf.split("\n", 1)
            self._emit_line(line)
        # Render current incomplete prose line live for smooth streaming (skip inside framed code cards)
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
                self._code_lines.append(trailing)
                self._code_hl_lines.append(self._cli._highlight_code_raw(trailing, self.code_lang))
                self._finalize_code_block()
            else:
                self._emit_line(trailing)
        elif self.in_code:
            self._finalize_code_block()
        self._flush_table()


def run_fullscreen_tui(
    cli_mod: Any,
    client: httpx.Client,
    base_url: str,
    token: str,
) -> Tuple[int, bool]:
    """Run the full-screen Claude-Code-style TUI.

    Returns (exit_code, switch_to_classic).
    """
    cli_mod.install_windows_close_hook()
    cli_mod.HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)

    state_lock = threading.Lock()
    state_cache: Dict[str, Any] = {"data": cli_mod.fetch_state(client, base_url), "ts": time.monotonic()}
    _cfg = (state_cache["data"] or {}).get("config") if isinstance(state_cache["data"], dict) else None
    if _cfg:
        set_language(get_language(_cfg))
        init_theme = str(((_cfg.get("ui") or {}) if isinstance(_cfg.get("ui"), dict) else {}).get("theme") or "dark").lower()
        cli_mod.set_ui_theme(init_theme)
    cli_mod.apply_terminal_osc_theme()
    start_background_update_check(cli_mod.PROJECT_ROOT, current_version=cli_mod.CLI_VERSION, config=_cfg)

    turn_history: List[Dict[str, Any]] = []
    answer_history: List[Dict[str, str]] = []
    trace_mode = "collapsed"  # collapsed | hidden | expanded
    trace_overlay_open = False
    trace_overlay_idx = 0
    switch_to_classic = False
    should_shutdown_on_exit = False
    toast_state: Dict[str, Any] = {"text": "", "until": 0.0}
    pending_approval: Dict[str, Any] = {"active": False, "toolName": "", "appName": "", "detail": ""}

    busy_lock = threading.Lock()
    busy_state: Dict[str, Any] = {
        "busy": False,
        "phase": "",
        "detail": "",
        "started_at": 0.0,
        "abort": threading.Event(),
        "steering": False,
    }
    queue_lock = threading.Lock()
    pending_queue: List[Dict[str, Any]] = []
    ctrl_c_last_ts = 0.0
    abort_confirm_until = 0.0
    app_ref: Dict[str, Optional[Application]] = {"app": None}
    input_buf_ref: Dict[str, Optional[Buffer]] = {"buf": None}

    def _invalidate() -> None:
        app = app_ref.get("app")
        if app is not None:
            try:
                app.invalidate()
            except Exception:
                pass

    def _show_toast(msg: str, duration_s: float = 2.6) -> None:
        toast_state["text"] = msg
        toast_state["until"] = time.monotonic() + duration_s
        _invalidate()

    def _on_drag_copy(selected: str) -> None:
        if _clipboard_set(selected):
            _show_toast(f"✓ 已自动复制 {len(selected)} 字到剪贴板")
        else:
            _show_toast("复制失败（请按住 Shift 拖选或用 /copy）")

    # Claude Code-style compact paste chips: [Image #1], [PDF #2: report.pdf], [Pasted text #3 +38 lines]
    paste_counter = 0
    paste_registry: Dict[str, Dict[str, str]] = {}
    last_collapsed_paste: Dict[str, Any] = {"chip": "", "text": "", "ts": 0.0}
    code_blocks_history: List[Dict[str, str]] = []

    def _register_file_chip(path: Path, display_name: str = "") -> str:
        nonlocal paste_counter
        paste_counter += 1
        ext = path.suffix.lower()
        name = display_name or path.name
        short_name = name if len(name) <= 28 else (name[:22] + "…" + ext)
        if ext in _SUPPORTED_PASTE_IMAGE_EXTS:
            chip = f"[Image #{paste_counter}]"
            kind = "image"
        elif ext == ".pdf":
            chip = f"[PDF #{paste_counter}: {short_name}]"
            kind = "file"
        elif ext in {".mp4", ".webm"}:
            chip = f"[Video #{paste_counter}: {short_name}]"
            kind = "video"
        else:
            chip = f"[File #{paste_counter}: {short_name}]"
            kind = "file"
        paste_registry[chip] = {"kind": kind, "path": str(path)}
        return chip

    def _stage_and_register_file(raw_bytes: bytes, ext: str, filename: str) -> Optional[str]:
        mime = _EXT_TO_IMAGE_MIME.get(ext.lower(), "application/octet-stream")
        saved_path: Optional[Path] = None
        try:
            r = client.post(
                f"{base_url}/api/media/upload",
                files={"file": (filename, raw_bytes, mime)},
                data={"inject": "false"},
                timeout=8.0,
            )
            if r.status_code == 200:
                item = (r.json() or {}).get("item") or {}
                if item.get("path"):
                    saved_path = Path(str(item["path"]))
        except Exception:
            pass
        if saved_path is None or not saved_path.exists():
            try:
                media_dir = cli_mod.PROJECT_ROOT / "media"
                media_dir.mkdir(parents=True, exist_ok=True)
                saved_path = media_dir / filename
                saved_path.write_bytes(raw_bytes)
            except Exception:
                return None
        return _register_file_chip(saved_path, display_name=filename)

    def _detect_single_local_file(raw: str) -> Optional[Path]:
        s = (raw or "").strip()
        if not s or "\n" in s or len(s) > 360:
            return None
        if len(s) >= 2 and s[0] == s[-1] and s[0] in {'"', "'"}:
            s = s[1:-1].strip()
        if not s:
            return None
        try:
            p = Path(s)
            if p.suffix.lower() in _SUPPORTED_PASTE_FILE_EXTS and p.is_file():
                return p.resolve()
        except Exception:
            return None
        return None

    def _handle_text_paste(raw_text: str) -> None:
        nonlocal paste_counter
        buf = input_buf_ref.get("buf")
        if buf is None or not raw_text:
            return
        norm = raw_text.replace("\r\n", "\n").replace("\r", "\n")

        # 1) Dragged/pasted single local file path (image, PDF, DOCX, TXT, etc.) -> stage + compact chip
        local_file = _detect_single_local_file(norm)
        if local_file is not None:
            try:
                chip = _stage_and_register_file(local_file.read_bytes(), local_file.suffix.lower(), local_file.name)
            except Exception:
                chip = _register_file_chip(local_file)
            if chip:
                sep = " " if (buf.text and not buf.text.endswith((" ", "\n"))) else ""
                buf.insert_text(f"{sep}{chip} ")
                _show_toast(f"✓ 已暂存并附加 {chip}")
                _invalidate()
                return

        # 2) "paste again to expand": pasting the exact same collapsed text again expands it
        now_ts = time.monotonic()
        if (
            last_collapsed_paste["chip"]
            and last_collapsed_paste["text"] == norm
            and (now_ts - float(last_collapsed_paste["ts"])) <= 8.0
            and last_collapsed_paste["chip"] in buf.text
        ):
            old_chip = last_collapsed_paste["chip"]
            new_full = buf.text.replace(old_chip, norm, 1)
            buf.document = Document(new_full, cursor_position=len(new_full))
            last_collapsed_paste.update({"chip": "", "text": "", "ts": 0.0})
            _show_toast("✓ 已展开粘贴原文本")
            _invalidate()
            return

        # 3) Long or multi-line paste (>= 4 lines or >= 300 chars) -> compact chip like Claude Code
        lines = norm.split("\n")
        if len(lines) >= 4 or len(norm) >= 300:
            paste_counter += 1
            if len(lines) > 1:
                chip = f"[Pasted text #{paste_counter} +{len(lines) - 1} lines]"
            else:
                chip = f"[Pasted text #{paste_counter} {len(norm)} chars]"
            paste_registry[chip] = {"kind": "text", "text": norm}
            last_collapsed_paste.update({"chip": chip, "text": norm, "ts": now_ts})
            sep = " " if (buf.text and not buf.text.endswith((" ", "\n"))) else ""
            buf.insert_text(f"{sep}{chip} ")
            _show_toast(f"已折叠粘贴 {chip} · 再次粘贴可展开", duration_s=3.2)
            _invalidate()
            return

        # 4) Short plain paste
        buf.insert_text(norm)
        _invalidate()

    def _expand_paste_chips(raw: str) -> str:
        if not paste_registry or "[" not in raw:
            return raw
        out = raw
        # Replace longest chip tokens first to prevent partial overlaps
        for chip in sorted(paste_registry.keys(), key=len, reverse=True):
            if chip not in out:
                continue
            meta = paste_registry[chip]
            k = meta.get("kind")
            if k in {"image", "video", "file"}:
                p = meta.get("path") or ""
                tag = "@img" if k == "image" else ("@video" if k == "video" else "@attach")
                repl = f'{tag}:"{p}"' if " " in p else f"{tag}:{p}"
            else:
                repl = meta.get("text") or ""
            out = out.replace(chip, repl)
        return out

    def _paste_into_composer() -> None:
        buf = input_buf_ref.get("buf")
        if buf is None:
            return
        # Prefer clipboard image or copied file (PDF/DOCX/TXT/Image) over plain text
        file_tuple = _clipboard_get_image_bytes()
        if file_tuple is not None:
            raw_bytes, ext, fname = file_tuple
            chip = _stage_and_register_file(raw_bytes, ext, fname)
            if chip:
                sep = " " if (buf.text and not buf.text.endswith((" ", "\n"))) else ""
                buf.insert_text(f"{sep}{chip} ")
                kb = max(1, len(raw_bytes) // 1024)
                _show_toast(f"✓ 已暂存并附加 {chip} ({kb} KB)")
                _invalidate()
                return
        pasted = _clipboard_get()
        if pasted:
            _handle_text_paste(pasted)
        else:
            _show_toast("剪贴板为空（支持文本、截图、PDF/文档）")

    transcript = TranscriptControl(
        on_change=_invalidate,
        on_copy=_on_drag_copy,
        on_right_click=_paste_into_composer,
    )
    _pal0 = cli_mod.theme_colors()
    transcript._sel_style = f"bg:{_pal0['sel_bg']} {_pal0['sel_fg']}"
    writer = _TranscriptStreamWriter(transcript)

    def make_console() -> Console:
        w = max(48, transcript.last_width - 1)
        return Console(
            file=writer,
            force_terminal=True,
            color_system="truecolor",
            width=w,
            legacy_windows=False,
        )

    announced_resume_ts = 0.0
    cached_resume_card_shown = False

    def emit_banner() -> None:
        nonlocal announced_resume_ts, cached_resume_card_shown
        c = make_console()
        with state_lock:
            st = state_cache.get("data")
        sess = (st or {}).get("session") if isinstance(st, dict) else {}
        resumed = (sess or {}).get("last_resumed_session")
        last_s = (sess or {}).get("last_session")
        if isinstance(resumed, dict) and resumed.get("ok") and resumed.get("ts"):
            announced_resume_ts = float(resumed.get("ts") or 0.0)
            cached_resume_card_shown = False
        elif isinstance(last_s, dict) and isinstance(last_s.get("preview"), list) and last_s.get("preview"):
            cached_resume_card_shown = True
        cli_mod.print_banner(c, base_url, st)
        writer.flush()

    reserved_cmds = tuple(c.split(" ", 1)[0] for c, _ in cli_mod.get_slash_commands()) + (
        "/tui", "/allow", "/deny", "/handoff", "/new", "/perm", "/checkpoint",
        "/history", "/effort", "/cost", "/doctor", "/add-dir",
    )
    feature_router = FeatureRouter(
        project_root=cli_mod.PROJECT_ROOT,
        cwd=Path.cwd(),
        reserved_commands=reserved_cmds,
    )

    def _apply_tui_language(next_lang: str, *, persist: bool = True, notify: bool = True) -> None:
        new_l = set_language(next_lang)
        if persist:
            try:
                r = client.post(f"{base_url}/api/config", json={"ui": {"language": new_l}}, timeout=6.0)
                if r.status_code == 200:
                    with state_lock:
                        state_cache["data"] = r.json()
                        state_cache["ts"] = time.monotonic()
            except Exception:
                pass
        if not answer_history and not _is_busy():
            transcript.clear()
            emit_banner()
        else:
            transcript.retheme(t_val)
        if notify:
            _show_toast("✓ Switched UI to English" if new_l == "en" else "✓ 终端界面已切换为简体中文")
        _invalidate()

    def _apply_tui_theme(next_theme: str, *, persist: bool = True, notify: bool = True) -> None:
        t_val = cli_mod.set_ui_theme(next_theme)
        pal = cli_mod.theme_colors(t_val)
        transcript._sel_style = f"bg:{pal['sel_bg']} {pal['sel_fg']}"
        cli_mod.apply_terminal_osc_theme(t_val)
        if persist:
            try:
                r = client.post(f"{base_url}/api/config", json={"ui": {"theme": t_val}}, timeout=6.0)
                if r.status_code == 200:
                    with state_lock:
                        state_cache["data"] = r.json()
                        state_cache["ts"] = time.monotonic()
            except Exception:
                pass
        if not answer_history and not _is_busy():
            transcript.clear()
            emit_banner()
        else:
            transcript.retheme(t_val)
        if notify:
            lbl = "明亮模式 (暖纸白)" if t_val == "light" else "暗黑模式 (霓虹硬边)"
            _show_toast(f"✓ 已切换至 {lbl}")
        _invalidate()

    def _set_permission_mode_sync(mode: str, *, silent: bool = False) -> None:
        m = mode.strip().lower()
        if m not in {"readonly", "ask", "auto"}:
            return
        labels = {
            "readonly": ("#38bdf8", "[只读]", "只读分析"),
            "ask": ("#f472b6", "[询问]", "每次询问"),
            "auto": ("#34d399", "[自动]", "自动放行"),
        }
        col, tag, desc = labels[m]
        try:
            r = client.post(f"{base_url}/api/permission", json={"mode": m}, timeout=10.0)
            if r.status_code == 200:
                data = r.json()
                if isinstance(data.get("state"), dict):
                    with state_lock:
                        state_cache["data"] = data["state"]
                        state_cache["ts"] = time.monotonic()
                _show_toast(f"权限已切换 → {tag} {desc}")
                if not silent:
                    c = make_console()
                    c.print(f"  [#7c85a6]权限已切换 →[/] [bold {col}]{tag}[/] [#e5e7eb]{desc}[/]  [#5b6385]·  Shift+Tab 循环切换[/]")
                    writer.flush()
                return
            _show_toast(f"权限切换失败 (HTTP {r.status_code})")
        except Exception as exc:
            _show_toast(f"权限切换失败: {exc}")

    def _resolve_approval_async(action: str) -> None:
        act_labels = {"allow_once": "允许一次", "always_allow": "始终允许", "deny": "已拒绝"}

        def _worker() -> None:
            try:
                r = client.post(f"{base_url}/api/tool/approve", json={"action": action}, timeout=10.0)
                ok = r.status_code == 200 and bool((r.json() or {}).get("ok"))
                if ok:
                    pending_approval["active"] = False
                    transcript.append_ansi_lines(
                        f"\033[38;2;74;222;128m  ↳ 审批操作: {act_labels.get(action, action)}\033[0m"
                    )
                    _show_toast(f"✓ 审批已执行: {act_labels.get(action, action)}")
                else:
                    _show_toast("未找到可点击的审批按钮（可输入 /browser 查看网页）")
            except Exception as exc:
                _show_toast(f"审批请求失败: {exc}")
            _invalidate()

        threading.Thread(target=_worker, daemon=True).start()

    def _extra_slash() -> List[Tuple[str, str]]:
        extra = list(feature_router.extra_slash_entries())
        is_en_s = get_language() == "en"
        extra.extend(
            [
                ("/steer", "Interrupt current turn & immediately send correction (or Alt+S)" if is_en_s else "生成中一键打断并立即插话改向（也可按 Alt+S）"),
                ("/queue", "View or clear queued follow-up messages" if is_en_s else "查看/撤销/清空生成期间的排队消息"),
                ("/tui classic", "Switch back to classic PromptSession mode" if is_en_s else "切回经典终端模式 (PromptSession)"),
            ]
        )
        return extra

    def _record_thought_steps(thought_buf: str) -> List[str]:
        seen: set[str] = set()
        steps: List[str] = []
        for raw_ln in thought_buf.splitlines():
            ln = raw_ln.strip()
            if not ln or re.match(r"^thinking(\s+it\s+through)?\.{0,3}$", ln, re.IGNORECASE):
                continue
            if ln not in seen:
                seen.add(ln)
                steps.append(ln)
        return steps

    def _stream_turn_in_worker(prompt_text: str) -> Tuple[int, str]:
        console = make_console()
        prepared = feature_router.preprocess_prompt(prompt_text, console)
        writer.flush()

        url = f"{base_url}/v1beta/models/gemini-web:streamGenerateContent?alt=sse"
        headers = {"x-goog-api-key": token, "Content-Type": "application/json"}
        payload = {"contents": [{"role": "user", "parts": [{"text": prepared}]}]}

        expand_thoughts = trace_mode == "expanded"
        hide_thoughts = trace_mode == "hidden"
        streamer = _TuiMarkdownStreamer(
            transcript,
            cli_mod,
            on_copy_code=lambda lang, code: _show_toast(
                f"✓ 已复制 {lang} 代码块 ({len(code.splitlines())} 行 / {len(code)} 字)"
            ),
            code_blocks_store=code_blocks_history,
        )
        thought_buf = ""
        thought_steps: List[str] = []
        emitted_milestones: set[str] = set()
        emitted_tool_keys: set[str] = set()
        thought_started: Optional[float] = None
        thought_elapsed = 0
        in_expanded_thought = False
        has_answer = False
        has_output = False
        answer_chunks: List[str] = []
        last_usage_meta: Optional[Dict[str, Any]] = None
        pending_approval["active"] = False

        with busy_lock:
            busy_state["phase"] = "Thinking"
            busy_state["detail"] = ""
            busy_state["started_at"] = time.monotonic()
            busy_state["stream_client"] = None
            busy_state["stream_resp"] = None
            abort_ev: threading.Event = busy_state["abort"]
            abort_ev.clear()
        _invalidate()

        started_at = time.monotonic()
        lsm_watch_stop = threading.Event()
        lsm_call_count = 0

        def _watch_local_lsm_calls() -> None:
            nonlocal lsm_call_count
            lsm_log = Path(r"D:\LSM-Standalone\logs\lsm.err.log")
            if not lsm_log.is_file():
                return
            try:
                pos = lsm_log.stat().st_size
            except Exception:
                return
            while not lsm_watch_stop.wait(0.35):
                try:
                    sz = lsm_log.stat().st_size
                    if sz < pos:
                        pos = 0
                    if sz <= pos:
                        continue
                    with lsm_log.open("r", encoding="utf-8", errors="replace") as fh:
                        fh.seek(pos)
                        chunk = fh.read()
                        pos = fh.tell()
                    for raw_l in chunk.splitlines():
                        if "Processing request of type CallToolRequest" in raw_l:
                            lsm_call_count += 1
                            with busy_lock:
                                busy_state["phase"] = "Tool"
                                busy_state["detail"] = f"Local Shell Mcp #{lsm_call_count}"
                            _invalidate()
                        elif "Processing request of type ListToolsRequest" in raw_l and lsm_call_count == 0:
                            with busy_lock:
                                if busy_state["phase"] in {"", "Working", "Thinking"}:
                                    busy_state["detail"] = "Local Shell Mcp connected"
                            _invalidate()
                except Exception:
                    continue

        threading.Thread(target=_watch_local_lsm_calls, daemon=True).start()
        try:
            with httpx.Client(trust_env=False) as stream_client:
                with busy_lock:
                    busy_state["stream_client"] = stream_client
                with stream_client.stream("POST", url, headers=headers, json=payload, timeout=None) as resp:
                    with busy_lock:
                        busy_state["stream_resp"] = resp
                    if resp.status_code != 200:
                        err_body = resp.read().decode("utf-8", errors="replace")
                        console.print(f"[bold #ef4444]HTTP {resp.status_code}:[/] {err_body}")
                        writer.flush()
                        return 1, ""

                    buf = ""
                    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
                    for chunk_bytes in resp.iter_bytes(chunk_size=128):
                        if abort_ev.is_set():
                            streamer.flush()
                            try:
                                stream_client.post(f"{base_url}/api/turn/stop", timeout=3.0)
                            except Exception:
                                pass
                            with busy_lock:
                                is_steering_now = bool(busy_state.get("steering"))
                            if not is_steering_now:
                                console.print(t("cli.stream.aborted"))
                                writer.flush()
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

                            # Structured bridgeEvent: 1 clean in-place line per tool call (never enters LLM context!)
                            b_ev = frame.get("bridgeEvent")
                            if isinstance(b_ev, dict) and b_ev.get("type") == "TOOL_EVENT":
                                has_output = True
                                status = str(b_ev.get("status") or "running")
                                tool_id = str(b_ev.get("toolId") or "t1")
                                app_name = str(b_ev.get("appName") or "Local Shell Mcp")
                                tool_name = str(b_ev.get("toolName") or "MCP Tool")
                                detail = str(b_ev.get("detail") or "").strip()
                                ev_key = f"{tool_id}|{status}|{tool_name}|{detail[:60]}"
                                if ev_key not in emitted_tool_keys:
                                    emitted_tool_keys.add(ev_key)
                                    t_bid = f"tool_{int(started_at * 1000)}_{tool_id}"
                                    is_lt_t = cli_mod.get_ui_theme() == "light"
                                    is_en_t = get_language() == "en"
                                    c_dim = "38;2;113;113;122" if is_lt_t else "38;2;148;163;184"
                                    c_hi = "1;38;2;24;24;27" if is_lt_t else "1;38;2;248;250;252"
                                    short_detail = f"  \033[{c_dim}m{detail[:84]}\033[0m" if detail else ""
                                    if status == "pending_approval":
                                        pending_approval.update(
                                            {"active": True, "toolName": tool_name, "appName": app_name, "detail": detail}
                                        )
                                        if is_lt_t:
                                            ap_hdr = "\033[1;38;2;180;83;9;48;2;254;243;199m ⚠  等待确认 \033[0m" if not is_en_t else "\033[1;38;2;180;83;9;48;2;254;243;199m ⚠  Approve \033[0m"
                                            ap_keys = "  \033[1;38;2;4;120;87m[y]允许一次\033[0m \033[38;2;113;113;122m/\033[0m \033[1;38;2;37;99;235m[a]始终允许\033[0m \033[38;2;113;113;122m/\033[0m \033[1;38;2;220;38;38m[n]拒绝\033[0m"
                                        else:
                                            ap_hdr = "\033[1;38;2;251;191;36;48;2;59;38;6m ⚠  等待确认 \033[0m" if not is_en_t else "\033[1;38;2;251;191;36;48;2;59;38;6m ⚠  Approve \033[0m"
                                            ap_keys = "  \033[1;38;2;74;222;128m[y]允许一次\033[0m \033[38;2;100;116;139m/\033[0m \033[1;38;2;56;189;248m[a]始终允许\033[0m \033[38;2;100;116;139m/\033[0m \033[1;38;2;248;113;113m[n]拒绝\033[0m"
                                        transcript.upsert_block(t_bid, [f"  {ap_hdr}  \033[{c_hi}m{tool_name}\033[0m{short_detail}{ap_keys}"])
                                        with busy_lock:
                                            busy_state["phase"] = "等待审批"
                                            busy_state["detail"] = f"{tool_name} (按 y允许一次 / a始终允许 / n拒绝)"
                                    elif status == "blocked_readonly":
                                        pending_approval.update(
                                            {"active": True, "toolName": tool_name, "appName": app_name, "detail": detail}
                                        )
                                        c_ro = "1;38;2;37;99;235" if is_lt_t else "1;38;2;56;189;248"
                                        transcript.upsert_block(
                                            t_bid,
                                            [f"  \033[{c_ro}m🔒 只读拦截\033[0m  \033[{c_hi}m{tool_name}\033[0m{short_detail}  \033[{c_dim}m([n]拒绝 / [y]临时允许)\033[0m"],
                                        )
                                        with busy_lock:
                                            busy_state["phase"] = "只读拦截"
                                            busy_state["detail"] = f"{tool_name} (按 n拒绝 / y临时允许)"
                                    elif status == "done":
                                        if pending_approval.get("active") and pending_approval.get("toolName") == tool_name:
                                            pending_approval["active"] = False
                                        c_ok = "38;2;4;120;87" if is_lt_t else "38;2;74;222;128"
                                        transcript.upsert_block(t_bid, [f"  \033[{c_ok}m✓\033[0m  \033[{c_dim}m{tool_name}\033[0m{short_detail}"])
                                    else:
                                        if pending_approval.get("active") and pending_approval.get("toolName") == tool_name:
                                            pending_approval["active"] = False
                                        c_run = "38;2;37;99;235" if is_lt_t else "38;2;56;189;248"
                                        run_lbl = "running…" if is_en_t else "执行中…"
                                        transcript.upsert_block(t_bid, [f"  \033[{c_run}m⚙  \033[{c_hi}m{tool_name}\033[0m  \033[{c_dim}m{run_lbl}\033[0m{short_detail}"])
                                        with busy_lock:
                                            busy_state["phase"] = "Tool"
                                            busy_state["detail"] = f"{tool_name}" + (f" · {detail[:48]}" if detail else "")
                                    _invalidate()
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
                                        thought_steps = _record_thought_steps(thought_buf)
                                        latest = thought_steps[-1] if thought_steps else ""
                                        with busy_lock:
                                            busy_state["phase"] = "Thinking"
                                            busy_state["detail"] = latest
                                        if not hide_thoughts:
                                            if expand_thoughts:
                                                if not in_expanded_thought:
                                                    transcript.append_ansi_lines(
                                                        "\033[1;38;2;34;211;238m✦\033[0m \033[1;38;2;192;132;252mThinking\033[0m"
                                                    )
                                                    in_expanded_thought = True
                                                for tln in txt.splitlines():
                                                    if tln.strip():
                                                        transcript.append_ansi_lines(
                                                            f"\033[38;2;124;58;237m  │ \033[38;2;165;180;252m{tln}\033[0m"
                                                        )
                                            elif (
                                                latest
                                                and latest not in emitted_milestones
                                                and len(emitted_milestones) < 12
                                                and not re.match(
                                                    r"^(?:正在连接|connecting to|connected to|local\s*shell\s*mcp)\b",
                                                    latest,
                                                    re.IGNORECASE,
                                                )
                                            ):
                                                emitted_milestones.add(latest)
                                                short_m = cli_mod._truncate_for_cols(latest, 86)
                                                if cli_mod.get_ui_theme() == "light":
                                                    transcript.append_ansi_lines(
                                                        f"\033[38;2;124;58;237m  · \033[38;2;100;100;110m{short_m}\033[0m"
                                                    )
                                                else:
                                                    transcript.append_ansi_lines(
                                                        f"\033[38;2;168;85;247m  · \033[38;2;148;163;184m{short_m}\033[0m"
                                                    )
                                        _invalidate()
                                    else:
                                        if not has_answer:
                                            if thought_started is not None:
                                                thought_elapsed = max(1, int(time.monotonic() - thought_started))
                                            if thought_steps and not expand_thoughts and not hide_thoughts:
                                                transcript.append_ansi_lines(
                                                    f"\033[38;2;244;114;182m✦\033[0m \033[38;2;148;163;184m"
                                                    f"Thought for {thought_elapsed}s · {len(thought_steps)} steps "
                                                    f"({t('cli.trace.hint_expand')})\033[0m\n"
                                                )
                                            elif in_expanded_thought:
                                                transcript.append_ansi_lines("")
                                            has_answer = True
                                            with busy_lock:
                                                busy_state["phase"] = "Generating"
                                                busy_state["detail"] = ""
                                            _invalidate()
                                        answer_chunks.append(txt)
                                        # Smooth reading-pace emission instead of slamming huge DOM chunks all at once
                                        if len(txt) <= 8 or streamer.is_inside_collapsed_code():
                                            streamer.feed(txt)
                                        else:
                                            t_len = len(txt)
                                            if t_len <= 90:
                                                step, delay = 3, 0.018
                                            elif t_len <= 280:
                                                step, delay = 6, 0.016
                                            else:
                                                step, delay = 14, 0.014
                                            pos_p = 0
                                            while pos_p < t_len:
                                                if abort_ev.is_set():
                                                    break
                                                if streamer.is_inside_collapsed_code():
                                                    streamer.feed(txt[pos_p:])
                                                    break
                                                end_p = min(t_len, pos_p + step)
                                                streamer.feed(txt[pos_p:end_p])
                                                pos_p = end_p
                                                if pos_p < t_len:
                                                    time.sleep(delay)
                    buf += decoder.decode(b"", final=True)

            streamer.flush()
            if not has_answer and thought_steps and not expand_thoughts and not hide_thoughts:
                thought_elapsed = max(1, int(time.monotonic() - (thought_started or started_at)))
                transcript.append_ansi_lines(
                    f"\033[38;2;244;114;182m✦\033[0m \033[38;2;148;163;184m"
                    f"Thought for {thought_elapsed}s · {len(thought_steps)} steps "
                    f"({t('cli.trace.hint_expand')})\033[0m"
                )
            if not has_output:
                transcript.append_ansi_lines("\033[38;2;100;116;139m(empty response)\033[0m")

            ans_md = "".join(answer_chunks)
            total_elapsed = max(0.1, time.monotonic() - started_at)
            # Detect Google Gemini Web's canned refusal / ~5-min timeout fallback and show an actionable local hint
            _ans_clean = ans_md.strip()
            _is_canned_refusal = bool(
                len(_ans_clean) <= 160
                and re.search(
                    r"(?:我只是一个(?:文本\s*AI|语言模型).{0,24}(?:没法帮到你|无法满足|不具备这方面的)|我无法提供这方面的帮助.{0,20}语言模型|I'm (?:just )?a (?:text-based AI|language model).{0,40}(?:can't help|outside of my capabilities))",
                    _ans_clean,
                    re.IGNORECASE,
                )
            )
            if _is_canned_refusal:
                is_light_r = cli_mod.get_ui_theme() == "light"
                is_en_r = get_language() == "en"
                w_col = "38;2;180;83;9" if is_light_r else "38;2;251;191;36"
                m_col = "38;2;82;82;91" if is_light_r else "38;2;148;163;184"
                if is_en_r:
                    tip_line = (
                        f"\033[1;{w_col}m  ⚠  Gemini Web fallback detected\033[0m "
                        f"\033[{m_col}m(Google backend refusal or ~5m Neon High timeout — not a bridge disconnect). "
                        f"Try /clear to reset long-chat inertia, or /think medium.\033[0m"
                    )
                else:
                    extra_t = f"（本轮耗时 {int(total_elapsed)}s，疑似触及 Neon 高思考 5 分钟上限或安全词拦截）" if total_elapsed >= 120 else "（Google 网页端模型兜底拒答，并非桥接断连）"
                    tip_line = (
                        f"\033[1;{w_col}m  ⚠  触发了 Gemini 网页端官方兜底拒答\033[0m "
                        f"\033[{m_col}m{extra_t}。建议输入 /clear 开全新对话摆脱旧上下文拒答惯性，或 /think medium 避免高思考超时。\033[0m"
                    )
                transcript.append_ansi_lines("")
                transcript.append_ansi_lines(tip_line)

            if total_elapsed >= 60.0:
                mins = int(total_elapsed // 60)
                secs = total_elapsed - mins * 60
                dur_str = f"{mins}m{secs:.1f}s"
            else:
                dur_str = f"{total_elapsed:.1f}s"
            done_clock = time.strftime("%H:%M:%S")
            in_tok = int((last_usage_meta or {}).get("promptTokenCount") or estimate_tokens(prepared))
            out_tok = int((last_usage_meta or {}).get("candidatesTokenCount") or estimate_tokens(ans_md))
            tot_tok = int((last_usage_meta or {}).get("totalTokenCount") or (in_tok + out_tok))
            is_light = cli_mod.get_ui_theme() == "light"
            is_en = get_language() == "en"
            done_badge = " ✓ Done " if is_en else " ✓ 任务已完成 "
            dur_lbl = f"{dur_str}" if is_en else f"耗时 {dur_str}"
            tok_lbl = f"~{tot_tok:,} tok" if is_en else f"本轮 ~{tot_tok:,} tok"
            io_lbl = f"(in {in_tok:,} / out {out_tok:,})" if is_en else f"(入 {in_tok:,} / 出 {out_tok:,})"
            if is_light:
                settle_line = (
                    f"\033[1;38;2;4;120;87;48;2;220;252;231m{done_badge}\033[0m  "
                    f"\033[1;38;2;24;24;27m{done_clock}\033[0m  \033[38;2;161;161;170m·\033[0m  "
                    f"\033[1;38;2;37;99;235m{dur_lbl}\033[0m  \033[38;2;161;161;170m·\033[0m  "
                    f"\033[1;38;2;190;24;93m{tok_lbl}\033[0m "
                    f"\033[38;2;100;100;110m{io_lbl}\033[0m"
                )
            else:
                settle_line = (
                    f"\033[1;38;2;74;222;128;48;2;12;41;32m{done_badge}\033[0m  "
                    f"\033[1;38;2;248;250;252m{done_clock}\033[0m  \033[38;2;100;116;139m·\033[0m  "
                    f"\033[1;38;2;56;189;248m{dur_lbl}\033[0m  \033[38;2;100;116;139m·\033[0m  "
                    f"\033[1;38;2;244;114;182m{tok_lbl}\033[0m "
                    f"\033[38;2;148;163;184m{io_lbl}\033[0m"
                )
            transcript.append_ansi_lines("")
            transcript.append_ansi_lines(settle_line)
            transcript.append_ansi_lines("")

            if ans_md.strip():
                answer_history.append({"prompt": prompt_text, "answer": ans_md.strip()})
            if thought_steps:
                turn_history.append(
                    {
                        "turn_no": len(turn_history) + 1,
                        "prompt": prepared,
                        "steps": list(thought_steps),
                        "elapsed_s": thought_elapsed or max(1, int(time.monotonic() - started_at)),
                    }
                )
            return 0, ans_md
        except Exception as exc:
            streamer.flush()
            if abort_ev.is_set():
                with busy_lock:
                    is_steering_now = bool(busy_state.get("steering"))
                if not is_steering_now:
                    console.print(t("cli.stream.aborted"))
                    writer.flush()
                return 130, "".join(answer_chunks)
            console.print(f"\n[bold #ef4444]Bridge connection error:[/] {exc}")
            writer.flush()
            return 1, ""
        finally:
            lsm_watch_stop.set()
            pending_approval["active"] = False
            with busy_lock:
                busy_state["stream_resp"] = None
                busy_state["stream_client"] = None
            with state_lock:
                state_cache["data"] = cli_mod.fetch_state(client, base_url)
                state_cache["ts"] = time.monotonic()

    def _is_instant_local_command(raw_text: str) -> bool:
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
            "/mcp", "/lsm",
        }:
            return True
        if any(
            low == cmd or low.startswith(cmd + " ")
            for cmd in (
                "/theme", "/lang", "/trace", "/browser", "/webwindow",
                "/perm", "/permissions", "/allow", "/copy", "/queue",
                "/cd", "/add-dir",
            )
        ):
            return True
        for prefix in ("/mcp ", "/lsm "):
            if low.startswith(prefix):
                sub = low[len(prefix):].strip().split(" ", 1)[0]
                if sub in {"status", "url", "pin", "token"}:
                    return True
        return False

    def _run_local_command_direct(user_in: str, *, use_dedicated_client: bool = False) -> bool:
        """Execute a local/non-web slash command. Returns True if handled."""
        nonlocal trace_mode, trace_overlay_open, trace_overlay_idx, switch_to_classic, should_shutdown_on_exit
        console = make_console()
        low = user_in.strip().lower()

        if low in {"/exit", "/quit", "exit", "quit"}:
            console.print(t("cli.exit.stopping"))
            writer.flush()
            should_shutdown_on_exit = True
            app = app_ref.get("app")
            if app is not None:
                app.exit(result=0)
            return True

        if low == "/tui classic":
            switch_to_classic = True
            app = app_ref.get("app")
            if app is not None:
                app.exit(result=0)
            return True

        if low in {"/ui", "/panel", "/companion"}:
            cli_mod.launch_companion_ui(console)
            writer.flush()
            return True

        if low == "/queue" or low.startswith("/queue "):
            arg = low.split(" ", 1)[1].strip() if " " in low else "list"
            is_en_q = get_language() == "en"
            with queue_lock:
                if arg in {"clear", "reset", "empty"}:
                    n = len(pending_queue)
                    pending_queue.clear()
                    msg = f"Cleared {n} queued message(s)." if is_en_q else f"已清空 {n} 条待发队列消息。"
                    console.print(f"[#22c55e]✓ {msg}[/]")
                    _show_toast(f"✓ {msg}")
                elif arg == "pop":
                    if pending_queue:
                        dropped = pending_queue.pop()
                        prev = cli_mod._truncate_for_cols(str(dropped.get("display") or "").splitlines()[0], 48)
                        msg = f"Removed last queued item: {prev}" if is_en_q else f"已撤销最后一条排队消息: {prev}"
                        console.print(f"[#eab308]{msg}[/]")
                        _show_toast(msg)
                    else:
                        console.print("[#7c85a6]Queue is empty.[/]" if is_en_q else "[#7c85a6]当前待发队列为空。[/]")
                else:
                    if not pending_queue:
                        console.print("[#7c85a6]Queue is empty.[/]" if is_en_q else "[#7c85a6]当前待发队列为空（生成期间直接输入回车即可排队）。[/]")
                    else:
                        hdr = f"Queued messages ({len(pending_queue)}):" if is_en_q else f"当前待发队列（共 {len(pending_queue)} 条）："
                        console.print(f"[bold #38bdf8]{hdr}[/]")
                        for qi, qitem in enumerate(pending_queue, start=1):
                            tag = "⚡ " if qitem.get("steer") else ""
                            prev = cli_mod._truncate_for_cols(str(qitem.get("display") or "").replace("\n", " "), 72)
                            console.print(f"  [bold]{qi}.[/] {tag}{prev}")
                        hint = "  Use /queue pop or /queue clear to manage." if is_en_q else "  可用 /queue pop 撤销末条，或 /queue clear 清空。"
                        console.print(f"[#7c85a6]{hint}[/]")
            writer.flush()
            _invalidate()
            return True

        if low == "/theme" or low.startswith("/theme "):
            arg = low.split(" ", 1)[1].strip() if " " in low else "toggle"
            cur_t = cli_mod.get_ui_theme()
            if arg in {"toggle", ""}:
                nxt_t = "light" if cur_t == "dark" else "dark"
            elif arg in {"light", "day", "bright", "白", "明亮", "浅色"}:
                nxt_t = "light"
            elif arg in {"dark", "night", "黑", "暗黑", "深色"}:
                nxt_t = "dark"
            else:
                console.print("[#7c85a6]用法: /theme [light|dark|toggle]（直接输入 /theme 在明暗之间切换）[/]")
                writer.flush()
                return True
            _apply_tui_theme(nxt_t, persist=True, notify=True)
            return True

        if low == "/lang" or low.startswith("/lang "):
            arg = low.split(" ", 1)[1].strip() if " " in low else ""
            avail = ", ".join(available_languages())
            if not arg:
                console.print(t("cli.lang.current", lang=get_language(), available=avail))
            elif arg in available_languages():
                _apply_tui_language(arg, persist=True, notify=True)
                console.print(t("cli.lang.switched", lang=get_language()))
            else:
                console.print(t("cli.lang.unsupported", lang=arg, available=avail))
            writer.flush()
            return True

        if low == "/trace" or low.startswith("/trace "):
            arg = low.split(" ", 1)[1].strip() if " " in low else ""
            if arg == "cycle":
                order = ["collapsed", "hidden", "expanded"]
                trace_mode = order[(order.index(trace_mode) + 1) % len(order)]
                labels = {
                    "collapsed": t("cli.trace.mode_collapsed_ctrlo"),
                    "hidden": t("cli.trace.mode_hidden_ctrlo"),
                    "expanded": t("cli.trace.mode_expanded_ctrlo"),
                }
                console.print(labels[trace_mode])
            elif arg == "on":
                trace_mode = "expanded"
                console.print(t("cli.trace.switched_on"))
            elif arg in {"off", "collapse", "collapsed"}:
                trace_mode = "collapsed"
                console.print(t("cli.trace.switched_off"))
            elif arg in {"hide", "none", "mute"}:
                trace_mode = "hidden"
                console.print(t("cli.trace.switched_hide"))
            else:
                if turn_history:
                    trace_overlay_idx = len(turn_history) - 1
                    trace_overlay_open = True
                else:
                    console.print(t("cli.trace.none_session"))
            writer.flush()
            _invalidate()
            return True

        if low in {"/browser", "/webwindow"} or low.startswith("/browser "):
            arg = low.split(" ", 1)[1].strip() if " " in low else "toggle"
            if arg not in {"show", "hide", "toggle", "start", "open", "relaunch", "restart"}:
                arg = "toggle"
            if use_dedicated_client:
                with httpx.Client(trust_env=False) as c_loc:
                    cli_mod.toggle_browser_window(console, c_loc, base_url, arg)
                    st_loc = cli_mod.fetch_state(c_loc, base_url)
            else:
                cli_mod.toggle_browser_window(console, client, base_url, arg)
                st_loc = cli_mod.fetch_state(client, base_url)
            writer.flush()
            with state_lock:
                state_cache["data"] = st_loc
                state_cache["ts"] = time.monotonic()
            _invalidate()
            return True

        if low in {"/perm", "/permissions"} or low.startswith(("/perm ", "/permissions ")):
            arg = low.split(" ", 1)[1].strip() if " " in low else ""
            if arg in {"readonly", "ask", "auto"}:
                _set_permission_mode_sync(arg, silent=False)
            else:
                with state_lock:
                    cur_p = str(((state_cache.get("data") or {}).get("config") or {}).get("permission_mode") or "ask").lower()
                console.print(f"[#60a5fa]当前权限模式:[/] [bold]{cur_p}[/]  ·  可选: `readonly` (只读) | `ask` (每次询问) | `auto` (自动放行) · 也可按 [bold]Shift+Tab[/] 循环切换")
                writer.flush()
            return True

        if low == "/allow" or low.startswith("/allow "):
            arg = low.split(" ", 1)[1].strip() if " " in low else ""
            _resolve_approval_async("always_allow" if arg == "always" else "allow_once")
            return True

        if low == "/deny":
            _resolve_approval_async("deny")
            return True

        if low == "/copy" or low.startswith("/copy "):
            arg = low.split(" ", 1)[1].strip() if " " in low else "last"
            if arg == "code" or arg.startswith("code "):
                if not code_blocks_history:
                    console.print("[#eab308]当前会话还没有可复制的代码块。[/]")
                    writer.flush()
                    return True
                sub_num = arg.split(" ", 1)[1].strip() if " " in arg else ""
                if sub_num.isdigit():
                    idx = int(sub_num) - 1
                    blk = code_blocks_history[idx] if 0 <= idx < len(code_blocks_history) else None
                else:
                    blk = code_blocks_history[-1]
                if not blk:
                    console.print(f"[#eab308]代码块编号超出范围（当前共 {len(code_blocks_history)} 个）。[/]")
                    writer.flush()
                    return True
                if _clipboard_set(blk["code"]):
                    console.print(f"[#22c55e]✓ 已复制 {blk['lang']} 代码块 ({len(blk['code'].splitlines())} 行)。[/]")
                    _show_toast(f"✓ 已复制 {blk['lang']} 代码块")
                else:
                    console.print("[#ef4444]写入剪贴板失败。[/]")
                writer.flush()
                return True
            if not answer_history:
                console.print("[#eab308]当前会话还没有可复制的回复。[/]")
                writer.flush()
                return True
            if arg == "prompt":
                target_txt = answer_history[-1]["prompt"]
                label = "最近一次提问"
            elif arg.isdigit():
                idx = int(arg) - 1
                if 0 <= idx < len(answer_history):
                    target_txt = answer_history[idx]["answer"]
                    label = f"第 {arg} 轮回复"
                else:
                    console.print(f"[#eab308]轮次超出范围（当前共 {len(answer_history)} 轮）。[/]")
                    writer.flush()
                    return True
            else:
                target_txt = answer_history[-1]["answer"]
                label = "最近一条回复"
            if _clipboard_set(target_txt):
                console.print(f"[#22c55e]✓ 已复制{label}到剪贴板 ({len(target_txt)} 字)。[/]")
                _show_toast(f"✓ 已复制{label} ({len(target_txt)} 字)")
            else:
                console.print("[#ef4444]写入剪贴板失败。[/]")
            writer.flush()
            return True

        if low in {"/help", "help", "?"}:
            cli_mod.print_help(console)
            writer.flush()
            return True

        if low in {"/cls", "/clear screen"}:
            transcript.clear()
            if use_dedicated_client:
                with httpx.Client(trust_env=False) as c_loc:
                    st_loc = cli_mod.fetch_state(c_loc, base_url)
            else:
                st_loc = cli_mod.fetch_state(client, base_url)
            with state_lock:
                state_cache["data"] = st_loc
                state_cache["ts"] = time.monotonic()
            emit_banner()
            return True

        # Local feature_router commands safe to run even while Gemini Web is streaming
        if use_dedicated_client and _is_instant_local_command(user_in):
            with httpx.Client(trust_env=False) as c_loc:
                handled, _ = feature_router.handle_command(
                    user_in=user_in,
                    console=console,
                    client=c_loc,
                    base_url=base_url,
                    send_turn=lambda _p: (0, ""),
                    fetch_state=lambda: cli_mod.fetch_state(c_loc, base_url),
                )
            writer.flush()
            _invalidate()
            return bool(handled)

        return False

    def _run_input_worker(user_in: str) -> None:
        console = make_console()
        was_aborted = False
        was_steering = False
        try:
            if _run_local_command_direct(user_in, use_dedicated_client=False):
                return

            low = user_in.strip().lower()
            if low == "/clear":
                transcript.clear()
                answer_history.clear()
                feature_router.reset_session_memory_flag()
                new_ok = False
                try:
                    r_new = client.post(f"{base_url}/api/session/new", json={}, timeout=22.0)
                    if r_new.status_code == 200:
                        d_new = r_new.json()
                        new_ok = bool(d_new.get("ok"))
                        if isinstance(d_new.get("state"), dict):
                            with state_lock:
                                state_cache["data"] = d_new["state"]
                                state_cache["ts"] = time.monotonic()
                except Exception:
                    pass
                if not new_ok:
                    with state_lock:
                        state_cache["data"] = cli_mod.fetch_state(client, base_url)
                        state_cache["ts"] = time.monotonic()
                emit_banner()
                _show_toast("✓ 已清屏并开启全新对话" if new_ok else "✓ 已清屏（扩展未连，未重置网页）")
                return

            handled, expanded_prompt = feature_router.handle_command(
                user_in=user_in,
                console=console,
                client=client,
                base_url=base_url,
                send_turn=_stream_turn_in_worker,
                fetch_state=lambda: cli_mod.fetch_state(client, base_url),
            )
            writer.flush()
            if handled:
                if expanded_prompt:
                    _stream_turn_in_worker(expanded_prompt)
                with state_lock:
                    state_cache["data"] = cli_mod.fetch_state(client, base_url)
                    state_cache["ts"] = time.monotonic()
                return

            _stream_turn_in_worker(user_in)
        finally:
            with busy_lock:
                was_aborted = busy_state["abort"].is_set()
                was_steering = bool(busy_state.get("steering"))
                busy_state["steering"] = False
                busy_state["busy"] = False
                busy_state["phase"] = ""
                busy_state["detail"] = ""
            _invalidate()

            # Drain next queued / steered turn automatically
            next_item: Optional[Dict[str, Any]] = None
            with queue_lock:
                if was_aborted and not was_steering:
                    # Manual double-Esc abort cancels pending follow-up queue cleanly
                    dropped_n = len(pending_queue)
                    pending_queue.clear()
                    if dropped_n > 0:
                        _show_toast(f"已打断当前任务并清空 {dropped_n} 条排队消息")
                elif pending_queue:
                    next_item = pending_queue.pop(0)

            if next_item is not None:
                if next_item.get("steer"):
                    # Wait briefly for Gemini Web Stop button & server turn_lock to settle before dispatching steer
                    deadline_s = time.monotonic() + 3.5
                    while time.monotonic() < deadline_s:
                        time.sleep(0.25)
                        try:
                            rh = client.get(f"{base_url}/api/health", timeout=1.5)
                            if rh.status_code == 200 and not (rh.json() or {}).get("busy"):
                                break
                        except Exception:
                            break
                _submit(str(next_item.get("display") or ""), str(next_item.get("expanded") or ""))

    def _enqueue_or_steer(display_text: str, expanded_text: str, *, steer: bool) -> None:
        is_en_q = get_language() == "en"
        preview = cli_mod._truncate_for_cols(display_text.replace("\n", " "), 76)
        is_light_q = cli_mod.get_ui_theme() == "light"
        if steer:
            with queue_lock:
                pending_queue.insert(0, {"display": display_text, "expanded": expanded_text, "steer": True})
            with busy_lock:
                busy_state["steering"] = True
            c_hi = "1;38;2;190;24;93" if is_light_q else "1;38;2;244;114;182"
            c_txt = "38;2;63;63;70" if is_light_q else "38;2;226;232;240"
            lbl = "Steer · interrupting & redirecting:" if is_en_q else "插话改向 · 正在打断当前生成并发送:"
            transcript.append_ansi_lines(f"\033[{c_hi}m  ⚡  {lbl}\033[0m \033[{c_txt}m{preview}\033[0m")
            _show_toast("⚡  Interrupting to steer…" if is_en_q else "⚡  正在打断当前回复并插话…")
            _trigger_instant_abort()
            return

        with queue_lock:
            pending_queue.append({"display": display_text, "expanded": expanded_text, "steer": False})
            q_pos = len(pending_queue)
        c_hi = "1;38;2;37;99;235" if is_light_q else "1;38;2;56;189;248"
        c_txt = "38;2;82;82;91" if is_light_q else "38;2;148;163;184"
        lbl = f"Queued (#{q_pos} · sends after turn):" if is_en_q else f"已加入待发队列 (#{q_pos} · 本轮结束后自动发送):"
        transcript.append_ansi_lines(f"\033[{c_hi}m  ↳ {lbl}\033[0m \033[{c_txt}m{preview}\033[0m")
        _show_toast(
            f"Queued #{q_pos} (Alt+S to steer now)" if is_en_q else f"已排队 #{q_pos}（如需立刻插话请用 /steer 或 Alt+S）",
            duration_s=3.0,
        )
        _invalidate()

    def _submit(display_text: str, expanded_text: Optional[str] = None, *, force_steer: bool = False) -> None:
        cleaned_disp = display_text.strip()
        cleaned_send = (expanded_text if expanded_text is not None else display_text).strip()
        if not cleaned_disp and not cleaned_send:
            return

        # Handle `/steer <msg>` syntax anywhere
        low_s = cleaned_send.lower()
        if low_s == "/steer" or low_s.startswith("/steer "):
            steer_body = cleaned_send[6:].strip()
            steer_disp = cleaned_disp[6:].strip() if cleaned_disp.lower().startswith("/steer") else steer_body
            if not steer_body:
                _show_toast("用法: /steer <纠偏内容>（或输入文字后直接按 Alt+S）")
                return
            cleaned_send = steer_body
            cleaned_disp = steer_disp or steer_body
            force_steer = True

        # Non-web local commands (e.g. /ui, /theme, /browser, /copy, /queue, /cd) execute immediately even while busy!
        if _is_busy():
            if not force_steer and _is_instant_local_command(cleaned_send):
                threading.Thread(
                    target=_run_local_command_direct,
                    args=(cleaned_send,),
                    kwargs={"use_dedicated_client": True},
                    daemon=True,
                ).start()
                return
            _enqueue_or_steer(cleaned_disp, cleaned_send, steer=force_steer)
            return

        with busy_lock:
            if busy_state["busy"]:
                _enqueue_or_steer(cleaned_disp, cleaned_send, steer=force_steer)
                return
            busy_state["busy"] = True
            busy_state["phase"] = "Working"
            busy_state["detail"] = ""
            busy_state["started_at"] = time.monotonic()
            busy_state["steering"] = False
            busy_state["abort"].clear()

        transcript.scroll_to_bottom()
        # Echo user prompt as a dynamic full-width highlighter stripe (stretches edge-to-edge on resize/fullscreen!)
        if cli_mod.get_ui_theme() == "light":
            hl_bg = "\033[48;2;254;240;138m"        # classic crisp yellow highlighter (#FEF08A)
            hl_full_bg = "bg:#fef08a"
            hl_bar = "\033[38;2;255;46;136m"        # neon pink left cap
            hl_prompt = "\033[1;38;2;219;39;119m"   # bold rose ❯
            hl_fg_first = "\033[1;38;2;17;24;39m"   # crisp ink black
            hl_fg_rest = "\033[38;2;39;39;42m"
        else:
            hl_bg = "\033[48;2;36;31;74m"           # luminous indigo-violet highlighter (#241F4A)
            hl_full_bg = "bg:#241f4a"
            hl_bar = "\033[38;2;244;114;182m"       # neon pink left cap
            hl_prompt = "\033[1;38;2;244;114;182m"  # bold neon pink ❯
            hl_fg_first = "\033[1;38;2;248;250;252m"
            hl_fg_rest = "\033[38;2;226;232;240m"

        user_lines = cleaned_disp.splitlines() or [""]
        echo_lines: List[str] = []
        for idx_u, u_ln in enumerate(user_lines):
            if idx_u == 0:
                echo_lines.append(f"{hl_bg}{hl_bar}▎ {hl_prompt}❯ {hl_fg_first}{u_ln}\033[0m")
            else:
                echo_lines.append(f"{hl_bg}{hl_bar}▎   {hl_fg_rest}{u_ln}\033[0m")
        transcript.append_ansi_lines("\n".join(echo_lines), full_bg=hl_full_bg)
        transcript.append_ansi_lines("")
        _invalidate()

        t_worker = threading.Thread(target=_run_input_worker, args=(cleaned_send,), daemon=True)
        t_worker.start()

    def _get_cached_state() -> Optional[Dict[str, Any]]:
        with state_lock:
            return state_cache.get("data")

    slash_completer = cli_mod.SlashCompleter(extra_provider=_extra_slash, state_provider=_get_cached_state)
    input_buffer = Buffer(
        name="composer",
        history=FileHistory(str(cli_mod.HISTORY_PATH)),
        completer=slash_completer,
        complete_while_typing=True,
        multiline=True,
    )
    input_buf_ref["buf"] = input_buffer

    def _auto_select_first_completion(buf: Buffer) -> None:
        cs = buf.complete_state
        if cs and cs.completions and cs.complete_index is None:
            cs.go_to_index(0)

    input_buffer.on_completions_changed += _auto_select_first_completion

    kb = KeyBindings()

    _CMDS_EXPECTING_ARG = {
        "/think", "/effort", "/model", "/mode", "/perm", "/permissions", "/mcp", "/lsm",
        "/browser", "/cd", "/add-dir", "/copy", "/rewind", "/checkpoint", "/plan",
        "/goal", "/resume", "/lang", "/trace", "/memory", "/review", "/tui", "/theme",
        "/steer", "/queue",
    }

    def _apply_completion_only(buf: Buffer, *, sync_fallback: bool = False) -> bool:
        """Apply highlighted completion into composer without submitting. Returns True if consumed."""
        cs = buf.complete_state
        comp = None
        if cs and cs.completions:
            comp = cs.current_completion or cs.completions[0]
        elif sync_fallback:
            raw_s = buf.text.lstrip()
            if raw_s.startswith("/") and " " not in raw_s.strip():
                comps = list(slash_completer.get_completions(buf.document, CompleteEvent()))
                if comps and comps[0].text.lower() != raw_s.strip().lower():
                    comp = comps[0]
        if comp is None:
            return False

        before_text = buf.text
        buf.apply_completion(comp)
        after_stripped = buf.text.strip()
        if buf.text != before_text:
            if after_stripped.lower() in _CMDS_EXPECTING_ARG and not buf.text.endswith(" "):
                buf.insert_text(" ")
                buf.start_completion(select_first=False)
            _invalidate()
            return True
        buf.cancel_completion()
        return False

    @kb.add("enter")
    def _on_enter(event) -> None:
        nonlocal trace_overlay_open
        if trace_overlay_open:
            trace_overlay_open = False
            _invalidate()
            return
        buf = event.current_buffer
        if cli_mod._is_shift_pressed_win32():
            buf.insert_text("\n")
            return
        if _apply_completion_only(buf, sync_fallback=True):
            return
        text_to_send = buf.text
        if not text_to_send.strip():
            return
        expanded_to_send = _expand_paste_chips(text_to_send)
        last_collapsed_paste.update({"chip": "", "text": "", "ts": 0.0})
        buf.append_to_history()
        buf.reset()
        _submit(text_to_send, expanded_to_send)

    @kb.add("escape", "s", eager=True)
    def _on_alt_s_steer(event) -> None:
        """Alt+S: immediately preempt current generation and send the composer text as a steering correction."""
        if trace_overlay_open:
            return
        buf = event.current_buffer
        text_to_send = buf.text
        if not text_to_send.strip():
            return
        expanded_to_send = _expand_paste_chips(text_to_send)
        last_collapsed_paste.update({"chip": "", "text": "", "ts": 0.0})
        buf.append_to_history()
        buf.reset()
        _submit(text_to_send, expanded_to_send, force_steer=True)

    @kb.add("escape", "enter")
    @kb.add("c-j")
    @kb.add("escape", "[", "1", "3", ";", "2", "u")
    def _on_newline(event) -> None:
        if not trace_overlay_open:
            event.current_buffer.insert_text("\n")

    @kb.add("tab")
    def _on_tab(event) -> None:
        buf = event.current_buffer
        if buf.complete_state and buf.complete_state.completions:
            _apply_completion_only(buf, sync_fallback=False)
        else:
            buf.start_completion(select_first=False)

    @kb.add("up")
    def _on_up(event) -> None:
        nonlocal trace_overlay_idx
        if trace_overlay_open and turn_history:
            trace_overlay_idx = (trace_overlay_idx - 1) % len(turn_history)
            _invalidate()
            return
        buf = event.current_buffer
        cs = buf.complete_state
        if cs and cs.completions:
            cur_idx = 0 if cs.complete_index is None else cs.complete_index
            cs.go_to_index((cur_idx - 1) % len(cs.completions))
            _invalidate()
            return
        if buf.document.cursor_position_row == 0:
            buf.history_backward()
        else:
            buf.cursor_up()

    @kb.add("down")
    def _on_down(event) -> None:
        nonlocal trace_overlay_idx
        if trace_overlay_open and turn_history:
            trace_overlay_idx = (trace_overlay_idx + 1) % len(turn_history)
            _invalidate()
            return
        buf = event.current_buffer
        cs = buf.complete_state
        if cs and cs.completions:
            cur_idx = -1 if cs.complete_index is None else cs.complete_index
            cs.go_to_index((cur_idx + 1) % len(cs.completions))
            _invalidate()
            return
        if buf.document.cursor_position_row >= buf.document.line_count - 1:
            buf.history_forward()
        else:
            buf.cursor_down()

    @kb.add("left")
    def _on_left(event) -> None:
        nonlocal trace_overlay_idx
        if trace_overlay_open and turn_history:
            trace_overlay_idx = (trace_overlay_idx - 1) % len(turn_history)
            _invalidate()
            return
        event.current_buffer.cursor_left()

    @kb.add("right")
    def _on_right(event) -> None:
        nonlocal trace_overlay_idx
        if trace_overlay_open and turn_history:
            trace_overlay_idx = (trace_overlay_idx + 1) % len(turn_history)
            _invalidate()
            return
        event.current_buffer.cursor_right()

    @kb.add("pageup")
    def _on_pgup(event) -> None:
        transcript.scroll_by(-14)

    @kb.add("pagedown")
    def _on_pgdn(event) -> None:
        transcript.scroll_by(14)

    @kb.add("end")
    def _on_end(event) -> None:
        if not transcript.follow_bottom:
            transcript.scroll_to_bottom()
        else:
            event.current_buffer.cursor_position = len(event.current_buffer.text)

    def _trigger_instant_abort() -> None:
        with busy_lock:
            if not busy_state["busy"]:
                return
            already = busy_state["abort"].is_set()
            busy_state["abort"].set()
            active_resp = busy_state.get("stream_resp")
            active_client = busy_state.get("stream_client")
        _invalidate()
        if already:
            return

        def _stopper() -> None:
            # 1) Immediately close blocking HTTP stream so iter_bytes() unblocks in <5ms
            for obj in (active_resp, active_client):
                if obj is not None:
                    try:
                        obj.close()
                    except Exception:
                        pass
            # 2) Tell bridge + Gemini Web to click Stop right away
            try:
                with httpx.Client(trust_env=False) as c:
                    c.post(f"{base_url}/api/turn/stop", timeout=3.0)
            except Exception:
                pass

        threading.Thread(target=_stopper, daemon=True).start()

    def _request_double_tap_abort() -> None:
        nonlocal abort_confirm_until
        now = time.monotonic()
        if now <= abort_confirm_until:
            abort_confirm_until = 0.0
            _trigger_instant_abort()
            return
        abort_confirm_until = now + 1.8
        _show_toast("⚠ 1.8s 内再按一次 Esc / Ctrl+C 确认打断任务", duration_s=1.8)
        _invalidate()

    # Do NOT use eager=True on escape so Alt+<key> / Ctrl+Alt+A screenshot combos are never misread as Esc!
    @kb.add("escape")
    def _on_esc(event) -> None:
        nonlocal trace_overlay_open
        if trace_overlay_open:
            trace_overlay_open = False
            _invalidate()
            return
        if transcript.clear_selection():
            return
        if event.current_buffer.complete_state:
            event.current_buffer.cancel_completion()
            return
        if _is_busy():
            _request_double_tap_abort()

    # Absorb common Alt / Ctrl+Alt screenshot shortcuts (e.g. Ctrl+Alt+A) harmlessly
    @kb.add("escape", "c-a")
    @kb.add("escape", "a")
    def _ignore_alt_a(event) -> None:
        return None

    @kb.add("s-tab", eager=True)
    def _on_shift_tab(event) -> None:
        with state_lock:
            cur = str(((state_cache.get("data") or {}).get("config") or {}).get("permission_mode") or "ask").lower()
        order = ["readonly", "ask", "auto"]
        nxt = order[(order.index(cur) + 1) % len(order)] if cur in order else "ask"
        threading.Thread(target=_set_permission_mode_sync, args=(nxt,), kwargs={"silent": True}, daemon=True).start()

    _approval_hotkey_filter = Condition(
        lambda: bool(pending_approval.get("active")) and not input_buffer.text and not trace_overlay_open
    )

    @kb.add("y", filter=_approval_hotkey_filter, eager=True)
    def _on_approve_once(event) -> None:
        _resolve_approval_async("allow_once")

    @kb.add("a", filter=_approval_hotkey_filter, eager=True)
    def _on_approve_always(event) -> None:
        _resolve_approval_async("always_allow")

    @kb.add("n", filter=_approval_hotkey_filter, eager=True)
    def _on_approve_deny(event) -> None:
        _resolve_approval_async("deny")

    @kb.add("c-v", eager=True)
    @kb.add("escape", "v", eager=True)
    def _on_ctrl_v(event) -> None:
        if not trace_overlay_open:
            _paste_into_composer()

    @kb.add(Keys.BracketedPaste, eager=True)
    def _on_bracketed_paste(event) -> None:
        if not trace_overlay_open and event.data:
            _handle_text_paste(event.data)

    @kb.add(Keys.Backspace)
    def _on_backspace(event) -> None:
        buf = event.current_buffer
        before = buf.document.text_before_cursor
        if paste_registry and before:
            trimmed = before[:-1] if before.endswith(" ") else before
            for chip in sorted(paste_registry.keys(), key=len, reverse=True):
                if trimmed.endswith(chip):
                    del_len = len(before) - (len(trimmed) - len(chip))
                    buf.delete_before_cursor(del_len)
                    _invalidate()
                    return
        buf.delete_before_cursor(1)

    @kb.add("c-c", eager=True)
    def _on_ctrl_c(event) -> None:
        nonlocal ctrl_c_last_ts, should_shutdown_on_exit, trace_overlay_open
        if trace_overlay_open:
            trace_overlay_open = False
            _invalidate()
            return
        if transcript.has_selection():
            sel_text = transcript.get_selected_text()
            transcript.clear_selection()
            if sel_text and _clipboard_set(sel_text):
                _show_toast(f"✓ 已复制选中内容 ({len(sel_text)} 字)")
            return
        if _is_busy():
            _request_double_tap_abort()
            return
        if event.current_buffer.text:
            event.current_buffer.reset()
            return
        now = time.monotonic()
        if now - ctrl_c_last_ts <= 2.0:
            should_shutdown_on_exit = True
            event.app.exit(result=0)
            return
        ctrl_c_last_ts = now
        transcript.append_ansi_lines("\033[38;2;148;163;184m再按一次 Ctrl+C 或输入 /exit 退出并清理后台进程。\033[0m")

    @kb.add("c-d", eager=True)
    def _on_ctrl_d(event) -> None:
        nonlocal should_shutdown_on_exit
        if not event.current_buffer.text:
            should_shutdown_on_exit = True
            event.app.exit(result=0)

    @kb.add("c-t", eager=True)
    def _on_ctrl_t(event) -> None:
        nonlocal trace_overlay_open, trace_overlay_idx
        if trace_overlay_open:
            trace_overlay_open = False
            _invalidate()
            return
        if not turn_history:
            transcript.append_ansi_lines("\033[38;2;100;116;139m当前暂无可查看的思考轨迹。\033[0m")
            return
        trace_overlay_idx = len(turn_history) - 1
        trace_overlay_open = True
        _invalidate()

    @kb.add("f2", eager=True)
    @kb.add("c-o", eager=True)
    def _on_f2(event) -> None:
        nonlocal trace_mode
        order = ["collapsed", "hidden", "expanded"]
        trace_mode = order[(order.index(trace_mode) + 1) % len(order)]
        labels = {
            "collapsed": t("cli.trace.mode_collapsed_f2"),
            "hidden": t("cli.trace.mode_hidden_f2"),
            "expanded": t("cli.trace.mode_expanded_f2"),
        }
        c = make_console()
        c.print(labels[trace_mode])
        writer.flush()

    def _is_busy() -> bool:
        with busy_lock:
            return bool(busy_state["busy"])

    def _get_activity_bar() -> StyleAndTextTuples:
        with busy_lock:
            if not busy_state["busy"]:
                return []
            phase = str(busy_state["phase"] or "Thinking")
            detail = str(busy_state["detail"] or "")
            elapsed = max(0, int(time.monotonic() - float(busy_state["started_at"] or time.monotonic())))
            aborting = busy_state["abort"].is_set()

        stars = [("#22d3ee", "▓"), ("#3b82f6", "✦"), ("#a855f7", "▓"), ("#f472b6", "✧")]
        st_col, st_ch = stars[int(time.monotonic() * 6) % len(stars)]
        label = "正在打断..." if aborting else f"{phase} ({elapsed}s)"
        frags: StyleAndTextTuples = [
            ("", " "),
            (f"bold {st_col}", st_ch),
            ("", " "),
            ("#e2e8f0", label),
        ]
        if detail and not aborting:
            cols = max(40, shutil.get_terminal_size((100, 30)).columns)
            avail = max(16, cols - len(label) - 24)
            short = cli_mod._truncate_for_cols(detail, avail)
            frags.extend([("#4c3d7a", "  ·  "), ("#a5b4fc", short)])
        frags.append(("#6b7294", "   (双击 Esc / Ctrl+C 打断)"))
        return frags

    def _get_inline_hint_text() -> str:
        raw = input_buffer.text.lstrip()
        if not raw.startswith("/"):
            return ""
        head = raw.split(" ", 1)[0].lower()
        hints = getattr(cli_mod, "SLASH_INLINE_HINTS", {})
        if head in hints:
            return hints[head]
        if len(raw) >= 2 and " " not in raw:
            for k, v in hints.items():
                if k.startswith(head):
                    return v
        return ""

    def _has_inline_hint() -> bool:
        return (not _is_busy()) and bool(_get_inline_hint_text())

    def _get_inline_hint_bar() -> StyleAndTextTuples:
        hint = _get_inline_hint_text()
        if not hint:
            return []
        return [
            ("#38bdf8", "  💡 "),
            ("#94a3b8", hint),
            ("#475569", "  ·  Tab 补全 / ↑↓ 选择 / Enter 确认"),
        ]

    def _has_pending_approval() -> bool:
        return bool(pending_approval.get("active"))

    def _get_approval_bar() -> StyleAndTextTuples:
        if not pending_approval.get("active"):
            return []
        tname = str(pending_approval.get("toolName") or "MCP Tool")
        detail = str(pending_approval.get("detail") or "")
        short_d = f" ({detail[:42]})" if detail else ""
        is_lt = cli_mod.get_ui_theme() == "light"
        is_en_a = get_language() == "en"
        if is_lt:
            bg = "bg:#fef3c7"
            return [
                (f"{bg} bold #92400e", " ⚠  Approval: " if is_en_a else " ⚠  等待审批: "),
                (f"{bg} bold #111827", tname),
                (f"{bg} #52525b", short_d),
                (f"{bg} #b45309", "  —  "),
                (f"{bg} bold #047857", "[y] Allow once" if is_en_a else "[y] 允许一次"),
                (f"{bg} #71717a", " · "),
                (f"{bg} bold #2563eb", "[a] Always" if is_en_a else "[a] 始终允许"),
                (f"{bg} #71717a", " · "),
                (f"{bg} bold #dc2626", "[n] Deny " if is_en_a else "[n] 拒绝 "),
            ]
        bg = "bg:#3b2606"
        return [
            (f"{bg} bold #fbbf24", " ⚠  Approval: " if is_en_a else " ⚠  等待审批: "),
            (f"{bg} bold #f8fafc", tname),
            (f"{bg} #cbd5e1", short_d),
            (f"{bg} #fbbf24", "  —  "),
            (f"{bg} bold #4ade80", "[y] Allow once" if is_en_a else "[y] 允许一次"),
            (f"{bg} #94a3b8", " · "),
            (f"{bg} bold #38bdf8", "[a] Always" if is_en_a else "[a] 始终允许"),
            (f"{bg} #94a3b8", " · "),
            (f"{bg} bold #f87171", "[n] Deny " if is_en_a else "[n] 拒绝 "),
        ]

    def _get_workspace_bar() -> StyleAndTextTuples:
        cols = max(40, shutil.get_terminal_size((100, 30)).columns)
        pal = cli_mod.theme_colors()
        ws_path = str(feature_router.cwd)
        left: StyleAndTextTuples = [
            (pal["muted"], "  "),
            (pal["text_sec"], ws_path),
        ]
        right: StyleAndTextTuples = []
        if _is_busy():
            with busy_lock:
                phase = str(busy_state["phase"] or "Thinking")
                detail = str(busy_state["detail"] or "")
                elapsed = max(0, int(time.monotonic() - float(busy_state["started_at"] or time.monotonic())))
                aborting = busy_state["abort"].is_set()
            frames = ["▙", "▛", "▜", "▟"]
            colors = (
                ["#2563eb", "#7c3aed", "#ff2e88", "#0891b2"]
                if cli_mod.get_ui_theme() == "light"
                else ["#38bdf8", "#818cf8", "#c084fc", "#f472b6"]
            )
            idx_f = int(time.monotonic() * 7) % len(frames)
            st_ch = frames[idx_f]
            st_col = colors[idx_f]
            confirming = (not aborting) and (time.monotonic() <= abort_confirm_until)
            is_en_ws = get_language() == "en"
            with queue_lock:
                q_cnt = len(pending_queue)
            if aborting:
                right = [(f"bold {pal['accent']}", f"{st_ch} {'Redirecting… ' if busy_state.get('steering') else ('Aborting… ' if is_en_ws else '正在打断… ')}")]
            elif confirming:
                right = [(f"bold {pal['accent']}", "⚠  Press Esc/Ctrl+C again to abort " if is_en_ws else "⚠  再按一次 Esc/Ctrl+C 确认打断 ")]
            else:
                lbl = f"{phase} ({elapsed}s)"
                right = [(f"bold {st_col}", st_ch), (pal["text"], f" {lbl}")]
                if q_cnt > 0:
                    q_tag = f" · Queued {q_cnt}" if is_en_ws else f" · 排队 {q_cnt}"
                    right.append((f"bold {pal['cyan']}", q_tag))
                if detail:
                    left_w_est = sum(max(0, get_cwidth(ch)) for _, txt in left for ch in txt)
                    avail = max(12, cols - left_w_est - len(lbl) - (32 if q_cnt > 0 else 22))
                    if avail >= 14:
                        right.append((pal["muted"], " · " + cli_mod._truncate_for_cols(detail, avail)))
                right.append((pal["dim"], " (Alt+S steer · 2×Esc) " if is_en_ws else " (Alt+S插话 · 双击Esc) "))
        elif transcript.has_selection():
            is_en_ws = get_language() == "en"
            right = [(f"bold {pal['cyan']}", "Selected · Ctrl+C copy / Esc clear " if is_en_ws else "已选中文本 · 按 Ctrl+C 复制 / Esc 取消 ")]
        elif (
            last_collapsed_paste["chip"]
            and (time.monotonic() - float(last_collapsed_paste["ts"])) <= 6.0
            and last_collapsed_paste["chip"] in input_buffer.text
        ):
            right = [(pal["muted"], "paste again to expand (再次粘贴可展开全文) ")]
        else:
            hint = _get_inline_hint_text()
            if hint:
                left_w_est = sum(max(0, get_cwidth(ch)) for _, txt in left for ch in txt)
                avail = max(16, cols - left_w_est - 10)
                right = [(pal["muted"], cli_mod._truncate_for_cols(hint, avail) + " ")]

        left_w = sum(max(0, get_cwidth(ch)) for _, txt in left for ch in txt)
        right_w = sum(max(0, get_cwidth(ch)) for _, txt in right for ch in txt)
        pad = cols - left_w - right_w
        if right and pad >= 2:
            return left + [("", " " * pad)] + right
        if left_w > cols - 2:
            return [(pal["muted"], "  "), (pal["text_sec"], cli_mod._truncate_for_cols(ws_path, max(16, cols - 4)))]
        return left

    def _get_status_bar() -> StyleAndTextTuples:
        with state_lock:
            st = state_cache.get("data")
        busy = _is_busy()
        cols = max(40, shutil.get_terminal_size((100, 30)).columns)
        pal = cli_mod.theme_colors()

        cfg = (st or {}).get("config") if isinstance(st, dict) else {}
        perm = str((cfg or {}).get("permission_mode") or "ask").lower()
        is_en = get_language() == "en"
        perm_map = (
            {
                "readonly": (f"bold {pal['cyan']}", "[RO]"),
                "ask": (f"bold {pal['accent']}", "[Ask]"),
                "auto": (f"bold {pal['ok']}", "[Auto]"),
            }
            if is_en
            else {
                "readonly": (f"bold {pal['cyan']}", "[只读]"),
                "ask": (f"bold {pal['accent']}", "[询问]"),
                "auto": (f"bold {pal['ok']}", "[自动]"),
            }
        )
        p_style, p_label = perm_map.get(perm, perm_map["ask"])

        # Left side: 权限 · 模型 · 模式 · 思考强度
        left: StyleAndTextTuples = [("", "  "), (p_style, p_label)]
        if not st or not st.get("ok"):
            left.extend([(pal["dim"], " · "), (pal["err"], "Offline" if is_en else "离线")])
        else:
            ext = st.get("extension") or {}
            model = cli_mod.format_model_display(ext.get("active_model"))
            default_mode = str((cfg or {}).get("gemini_mode") or "chat").title()
            mode = ext.get("chat_mode") or default_mode
            raw_think = ext.get("thinking_level") or (str((cfg or {}).get("thinking_level") or "") if mode.lower() == "chat" else "")
            think_badge = _format_think_badge(raw_think) or ("Default" if is_en else "默认")
            think_prefix = "Think:" if is_en else "思考:"
            left.extend([
                (pal["dim"], " · "),
                (f"bold {pal['text']}", model),
                (pal["dim"], " · "),
                (pal["text_sec"], mode),
                (pal["dim"], " · "),
                (pal["text_sec"], f"{think_prefix}{think_badge}"),
                (pal["muted"], "  (Shift+Tab)"),
            ])

        # Right side: compact live telemetry or toast
        now_t = time.monotonic()
        if toast_state["text"] and now_t < toast_state["until"]:
            right: StyleAndTextTuples = [(f"bold {pal['ok']}", str(toast_state["text"]) + " ")]
        elif not transcript.follow_bottom:
            right = [(f"bold {pal['warn']}", "↑ Scrolled (End) " if is_en else "↑ 已滚动 (End回底) ")]
        elif st and st.get("ok"):
            connected = bool(st.get("extension_connected"))
            sess = st.get("session") or {}
            off = (st.get("usage") or {}).get("official") or {}
            dot_s = (
                (pal["err"], "●Off" if is_en else "●断开")
                if not connected
                else ((pal["warn"], "●Gen" if is_en else "●生成") if (busy or sess.get("busy")) else (pal["ok"], "●"))
            )
            turns = int(sess.get("turn_count") or 0)
            est_tok = int(sess.get("est_total_tokens") or 0)
            hard_tok = max(1, int(sess.get("hard_warn_tokens") or 250000))
            ctx_pct = int(sess.get("context_pct")) if sess.get("context_pct") is not None else min(100, round(est_tok / hard_tok * 100))
            if turns > 0 and ctx_pct == 0:
                ctx_pct = 1
            thr_pct = int(sess.get("auto_handoff_threshold_pct") or 60)
            ctx_col = pal["err"] if ctx_pct >= max(thr_pct + 15, 85) else (pal["warn"] if ctx_pct >= thr_pct else pal["cyan"])
            ctx_txt = f" {turns}t/{ctx_pct}%" if is_en else f" {turns}轮/{ctx_pct}%"
            right = [dot_s, (f"bold {ctx_col}", ctx_txt)]
            cur_pct = off.get("currentPct")
            if isinstance(cur_pct, (int, float)):
                cur_rem = max(0, int(100 - cur_pct))
                q_col = pal["err"] if cur_rem <= 15 else (pal["warn"] if cur_rem <= 40 else pal["ok"])
                q_txt = f"{cur_rem}% left" if is_en else f"余{cur_rem}%"
                right.extend([(pal["dim"], " · "), (q_col, q_txt)])
            lsm_badge = cli_mod._read_solo_lsm_badge()
            if lsm_badge:
                short_lsm = ("MCP" if "固定" in lsm_badge else "MCP-Tmp") if is_en else ("MCP固定" if "固定" in lsm_badge else "MCP临时")
                right.extend([(pal["dim"], " · "), (pal["accent"], short_lsm)])
            right.append((pal["muted"], " "))
        else:
            right = [(pal["muted"], "/help ")]

        left_w = sum(max(0, get_cwidth(ch)) for _, txt in left for ch in txt)
        right_w = sum(max(0, get_cwidth(ch)) for _, txt in right for ch in txt)
        pad = cols - left_w - right_w
        if pad >= 2:
            return left + [("", " " * pad)] + right
        return left

    def _get_trace_overlay_text() -> StyleAndTextTuples:
        if not turn_history:
            return [("#94a3b8", "暂无思考轨迹")]
        idx = max(0, min(len(turn_history) - 1, trace_overlay_idx))
        turn = turn_history[idx]
        steps = turn.get("steps") or []
        elapsed_s = int(turn.get("elapsed_s") or 1)
        prompt_s = str(turn.get("prompt") or "").splitlines()[0][:72]
        nav = f"  [{idx + 1}/{len(turn_history)}]" if len(turn_history) > 1 else ""
        frags: StyleAndTextTuples = [
            ("bold #60a5fa", f" ✦ 思考轨迹 · 第 {turn.get('turn_no', idx + 1)} 轮"),
            ("#94a3b8", f" ({elapsed_s}s · {len(steps)} steps){nav}\n"),
            ("#7dd3fc", f" ❯ {prompt_s}\n"),
            ("#3f4654", " " + "─" * 64 + "\n\n"),
        ]
        for i, s in enumerate(steps, start=1):
            frags.append(("#7c3aed", f"  {i:>2}. │ "))
            frags.append(("#dbeafe", f"{s}\n"))
        frags.append(("#6b7294", "\n  ←/→ 切换轮次  ·  Esc / Ctrl+T / Enter 关闭"))
        return frags

    prompt_prefix = Window(
        width=2,
        content=FormattedTextControl(lambda: [("class:prompt", "❯ ")]),
        dont_extend_height=True,
    )
    composer_input = Window(
        content=BufferControl(buffer=input_buffer, focus_on_click=True),
        height=Dimension(min=1, max=6),
        dont_extend_height=True,
        wrap_lines=True,
    )

    body = HSplit(
        [
            Window(content=transcript, wrap_lines=False, always_hide_cursor=True),
            ConditionalContainer(
                content=Window(height=1, content=FormattedTextControl(_get_approval_bar)),
                filter=Condition(_has_pending_approval),
            ),
            Window(height=1, content=FormattedTextControl(_get_workspace_bar)),
            Window(height=1, char="─", style="class:rule"),
            VSplit([prompt_prefix, composer_input]),
            Window(height=1, char="─", style="class:rule"),
            Window(height=1, content=FormattedTextControl(_get_status_bar), style="class:statusbar"),
        ]
    )

    trace_overlay = ConditionalContainer(
        content=Frame(
            body=Window(
                content=FormattedTextControl(_get_trace_overlay_text),
                wrap_lines=True,
                style="class:overlay",
            ),
            title="Thinking Trajectory",
            style="class:overlay-frame",
        ),
        filter=Condition(lambda: trace_overlay_open),
    )

    root_container = FloatContainer(
        content=body,
        floats=[
            Float(
                xcursor=True,
                ycursor=True,
                content=CompletionsMenu(max_height=10, scroll_offset=1),
            ),
            Float(
                left=4,
                right=4,
                top=2,
                bottom=5,
                content=trace_overlay,
            ),
        ],
    )

    _pt_style_cache: Dict[str, PTStyle] = {}

    def _build_pt_style() -> PTStyle:
        t_key = cli_mod.get_ui_theme()
        cached = _pt_style_cache.get(t_key)
        if cached is not None:
            return cached
        pal = cli_mod.theme_colors(t_key)
        built = PTStyle.from_dict(
            {
                "": f"bg:{pal['bg']} {pal['fg']}",
                "rule": f"bg:{pal['bg']} {pal['rule']}",
                "prompt": f"bg:{pal['bg']} bold {pal['accent']}",
                "statusbar": f"bg:{pal['bg']} {pal['text_sec']}",
                "overlay": f"bg:{pal['overlay_bg']} {pal['text']}",
                "overlay-frame": f"bg:{pal['overlay_bg']} {pal['border']}",
                "frame.border": pal["border"],
                "frame.label": f"bold {pal['accent']}",
                "completion-menu": f"bg:{pal['menu_bg']} {pal['menu_fg']}",
                "completion-menu.completion": f"noreverse bg:{pal['menu_bg']} {pal['menu_fg']}",
                "completion-menu.completion.current": f"noreverse bg:{pal['menu_cur_bg']} {pal['menu_cur_fg']} bold",
                "completion-menu.meta.completion": f"noreverse bg:{pal['menu_meta_bg']} {pal['menu_meta_fg']}",
                "completion-menu.meta.completion.current": f"noreverse bg:{pal['menu_meta_cur_bg']} {pal['menu_meta_cur_fg']}",
                "scrollbar.background": f"bg:{pal['menu_meta_bg']}",
                "scrollbar.button": f"bg:{pal['border']}",
            }
        )
        _pt_style_cache[t_key] = built
        return built

    pt_style = DynamicStyle(_build_pt_style)

    stop_poller = threading.Event()

    def _state_poller() -> None:
        nonlocal announced_resume_ts, cached_resume_card_shown
        poll_started = time.monotonic()
        last_sig: Any = None
        while not stop_poller.is_set():
            # Fast polling (0.6s) during initial startup sync so live session summary appears immediately
            wait_s = 0.6 if (announced_resume_ts == 0.0 and (time.monotonic() - poll_started) < 16.0) else 2.0
            stop_poller.wait(wait_s)
            if stop_poller.is_set():
                break
            st = cli_mod.fetch_state(client, base_url)
            with state_lock:
                state_cache["data"] = st
                state_cache["ts"] = time.monotonic()
            need_redraw = False
            if isinstance(st, dict):
                # Sync live theme & language toggled from Companion UI
                ui_cfg = (st.get("config") or {}).get("ui") if isinstance(st.get("config"), dict) else None
                remote_theme = str((ui_cfg or {}).get("theme") or "").strip().lower()
                if remote_theme in {"dark", "light"} and remote_theme != cli_mod.get_ui_theme():
                    _apply_tui_theme(remote_theme, persist=False, notify=True)
                    need_redraw = True
                remote_lang = str((ui_cfg or {}).get("language") or "").strip().lower()
                if remote_lang in {"zh", "en"} and remote_lang != get_language():
                    _apply_tui_language(remote_lang, persist=False, notify=True)
                    need_redraw = True
                sess = st.get("session") or {}
                resumed = sess.get("last_resumed_session")
                if isinstance(resumed, dict) and resumed.get("ok"):
                    rts = float(resumed.get("ts") or 0.0)
                    if rts > announced_resume_ts:
                        announced_resume_ts = rts
                        need_redraw = True
                        if not answer_history and not _is_busy():
                            # Refresh banner cleanly in-place so "syncing…" / "正在自动续接…" turns into the final card without duplicates!
                            transcript.clear()
                            emit_banner()
                            cached_resume_card_shown = False
                        elif not cached_resume_card_shown:
                            r_title = str(resumed.get("title") or ("Last Session" if get_language() == "en" else "最近会话"))
                            r_turns = int(sess.get("turn_count") or resumed.get("turns") or 0)
                            r_pct = int(sess.get("context_pct") or 0)
                            c = make_console()
                            for ln in cli_mod.render_resumed_session_card(
                                r_title, r_turns, r_pct, resumed.get("preview"), width=max(60, transcript.last_width - 2)
                            ):
                                c.print(ln)
                            c.print()
                            writer.flush()
                ext = st.get("extension") or {}
                cfg_p = st.get("config") or {}
                off = (st.get("usage") or {}).get("official") or {}
                sig = (
                    bool(st.get("ok")),
                    bool(st.get("extension_connected")),
                    bool(sess.get("busy")),
                    str(cfg_p.get("permission_mode") or ""),
                    str(ext.get("active_model") or ""),
                    str(ext.get("chat_mode") or ""),
                    str(ext.get("thinking_level") or ""),
                    int(sess.get("turn_count") or 0),
                    int(sess.get("context_pct") or 0),
                    off.get("currentPct"),
                    cli_mod._read_solo_lsm_badge(),
                )
            else:
                sig = None
            if need_redraw or sig != last_sig:
                last_sig = sig
                _invalidate()

    def _spinner_ticker() -> None:
        while not stop_poller.is_set():
            did_scroll = transcript.tick_drag_autoscroll()
            if _is_busy():
                _invalidate()
                stop_poller.wait(0.10)
            elif did_scroll:
                stop_poller.wait(0.07)
            else:
                if toast_state["text"] and time.monotonic() >= toast_state["until"]:
                    toast_state["text"] = ""
                    _invalidate()
                stop_poller.wait(0.12)

    app: Application[int] = Application(
        layout=Layout(root_container, focused_element=composer_input),
        key_bindings=kb,
        style=pt_style,
        full_screen=True,
        mouse_support=True,
        color_depth=ColorDepth.TRUE_COLOR,
        enable_page_navigation_bindings=False,
    )
    # Replace prompt_toolkit's 1003h (any-event hover tracking) with 1002h (button-drag tracking)
    # so moving the mouse over text without holding a button NEVER floods events or flickers the screen!
    _out_vt = getattr(app.output, "vt100_output", app.output)
    if hasattr(_out_vt, "write_raw") and hasattr(_out_vt, "enable_mouse_support"):
        def _enable_drag_only_mouse() -> None:
            _out_vt.write_raw("\x1b[?1000h\x1b[?1002h\x1b[?1015h\x1b[?1006h")

        def _disable_drag_only_mouse() -> None:
            _out_vt.write_raw("\x1b[?1000l\x1b[?1002l\x1b[?1015l\x1b[?1006l\x1b[?1003l")

        _out_vt.enable_mouse_support = _enable_drag_only_mouse
        _out_vt.disable_mouse_support = _disable_drag_only_mouse

    app_ref["app"] = app

    # Seed welcome banner before entering event loop
    emit_banner()

    poller_thread = threading.Thread(target=_state_poller, daemon=True)
    ticker_thread = threading.Thread(target=_spinner_ticker, daemon=True)
    poller_thread.start()
    ticker_thread.start()

    try:
        rc = app.run() or 0
    finally:
        stop_poller.set()

    if should_shutdown_on_exit:
        cli_mod.shutdown_all_processes()
    return int(rc), switch_to_classic
