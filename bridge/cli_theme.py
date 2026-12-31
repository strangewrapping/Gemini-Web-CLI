"""Shared CLI/TUI color palettes, Windows Terminal OSC theme sync, and cell-width helpers."""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Dict, Optional

from rich.cells import cell_len, get_character_cell_size

from bridge.constants import get_lsm_standalone_root

_ANSI_STRIP_RE = re.compile(r"\033\[[0-9;]*m|\033\]8;[^\033\x07]*(?:\033\\|\x07)")

_UI_THEME = "dark"

THEME_PALETTES: Dict[str, Dict[str, str]] = {
    "dark": {
        "bg": "#0b0d17",
        "fg": "#eef1fa",
        "cursor": "#f472b6",
        "border": "#5b4b8a",
        "rule": "#4c3d7a",
        "text": "#f1f5f9",
        "text_sec": "#cbd5e1",
        "muted": "#7c85a6",
        "dim": "#5b6385",
        "accent": "#f472b6",
        "cyan": "#38bdf8",
        "purple": "#c4b5fd",
        "ok": "#34d399",
        "warn": "#fbbf24",
        "err": "#fb7185",
        "code_border": "#7c3aed",
        "code_lang": "#22d3ee",
        "code_bg": "#1e293b",
        "code_fg": "#7dd3fc",
        "sel_bg": "#4c1d95",
        "sel_fg": "#ffffff",
        "menu_bg": "#111322",
        "menu_fg": "#e2e8f0",
        "menu_cur_bg": "#6d28d9",
        "menu_cur_fg": "#ffffff",
        "menu_meta_bg": "#0d0f1c",
        "menu_meta_fg": "#94a3b8",
        "menu_meta_cur_bg": "#4c1d95",
        "menu_meta_cur_fg": "#f5d0fe",
        "overlay_bg": "#0f1120",
        "pygments_style": "one-dark",
    },
    "light": {
        "bg": "#f6f4ee",
        "fg": "#18181b",
        "cursor": "#ff2e88",
        "border": "#18181b",
        "rule": "#18181b",
        "text": "#18181b",
        "text_sec": "#3f3f46",
        "muted": "#64646e",
        "dim": "#71717a",
        "accent": "#ff2e88",
        "cyan": "#2563eb",
        "purple": "#7c3aed",
        "ok": "#047857",
        "warn": "#b45309",
        "err": "#e11d48",
        "code_border": "#2563eb",
        "code_lang": "#2563eb",
        "code_bg": "#ebe7dc",
        "code_fg": "#1e3a8a",
        "sel_bg": "#bfdbfe",
        "sel_fg": "#18181b",
        "menu_bg": "#ffffff",
        "menu_fg": "#18181b",
        "menu_cur_bg": "#ff2e88",
        "menu_cur_fg": "#ffffff",
        "menu_meta_bg": "#f1efe8",
        "menu_meta_fg": "#52525b",
        "menu_meta_cur_bg": "#e61e75",
        "menu_meta_cur_fg": "#ffffff",
        "overlay_bg": "#ffffff",
        "pygments_style": "friendly",
    },
}


def get_ui_theme() -> str:
    return _UI_THEME


def set_ui_theme(theme: str) -> str:
    global _UI_THEME
    _UI_THEME = "light" if str(theme or "dark").strip().lower() == "light" else "dark"
    return _UI_THEME


def theme_colors(theme: Optional[str] = None) -> Dict[str, str]:
    key = (theme or _UI_THEME or "dark").lower()
    return THEME_PALETTES["light" if key == "light" else "dark"]


def sync_wt_profile_scheme(theme: Optional[str] = None) -> None:
    """Keep dedicated Windows Terminal profile 'Gemini Web Bridge' colorScheme synced."""
    if os.name != "nt":
        return
    target_scheme = "Gemini Riso Light" if (theme or _UI_THEME or "dark").lower() == "light" else "Gemini Neon Pixel"
    local_app = os.environ.get("LOCALAPPDATA") or ""
    if not local_app:
        return
    candidates = [
        Path(local_app) / "Packages" / "Microsoft.WindowsTerminal_8wekyb3d8bbwe" / "LocalState" / "settings.json",
        Path(local_app) / "Packages" / "Microsoft.WindowsTerminalPreview_8wekyb3d8bbwe" / "LocalState" / "settings.json",
    ]
    for sp in candidates:
        if not sp.is_file():
            continue
        try:
            data = json.loads(sp.read_text(encoding="utf-8-sig"))
            plist = ((data.get("profiles") or {}).get("list")) if isinstance(data, dict) else None
            if not isinstance(plist, list):
                continue
            changed = False
            for prof in plist:
                if isinstance(prof, dict) and (
                    prof.get("guid") == "{a9e4c812-7b3d-4f6a-9c5e-2d8f1a6b4c90}"
                    or prof.get("name") == "Gemini Web Bridge"
                ):
                    if prof.get("colorScheme") != target_scheme:
                        prof["colorScheme"] = target_scheme
                        changed = True
                    break
            if changed:
                sp.write_text(json.dumps(data, ensure_ascii=False, indent=4) + "\n", encoding="utf-8")
        except Exception:
            pass
        break


def apply_terminal_osc_theme(theme: Optional[str] = None) -> None:
    """Emit OSC 11/10/12 so Windows Terminal outer padding matches dark/light theme."""
    pal = theme_colors(theme)
    try:
        out = getattr(sys, "__stdout__", None) or sys.stdout
        if out and hasattr(out, "write"):
            out.write(f"\033]11;{pal['bg']}\007\033]10;{pal['fg']}\007\033]12;{pal['cursor']}\007")
            out.flush()
    except Exception:
        pass
    sync_wt_profile_scheme(theme)


def format_model_display(raw_model: Optional[str]) -> str:
    """Normalize short Gemini Web codenames (e.g. Neon -> Gemini Neon)."""
    s = str(raw_model or "").strip()
    if not s or s.lower() in {"web", "unknown"}:
        return "Gemini Web"
    if "—" in s:
        s = s.split("—")[-1].strip()
    s = re.sub(r"\s*\(locked\)$", "", s, flags=re.I).strip()
    if s.lower().startswith("gemini"):
        return s
    if s in {"自动", "Auto", "auto"}:
        return "Gemini Auto"
    return f"Gemini {s}"


def _read_solo_lsm_badge() -> str:
    """Read optional standalone LSM runtime/session.json for fixed/ephemeral MCP badge."""
    lsm_root = get_lsm_standalone_root(respect_pytest=True)
    if lsm_root is None:
        return ""
    sess_path = lsm_root / "runtime" / "session.json"
    if not sess_path.exists():
        return ""
    try:
        data = json.loads(sess_path.read_text(encoding="utf-8"))
        if str(data.get("tunnel_provider") or "").lower() == "tailscale":
            return "MCP 固定域名"
        if data.get("mcp_url"):
            return "MCP 临时隧道"
    except Exception:
        pass
    return ""


def _truncate_for_cols(text: str, max_cols: int) -> str:
    """Truncate text cleanly by Unicode terminal cell width (CJK/Emoji-safe)."""
    if max_cols <= 1:
        return "…" if text else ""
    if cell_len(text) <= max_cols:
        return text
    width = 0
    out = []
    for ch in text:
        cw = get_character_cell_size(ch)
        if width + cw > max_cols - 1:
            out.append("…")
            break
        out.append(ch)
        width += cw
    return "".join(out)


def _visual_rows_for_line(line: str, cols: int) -> int:
    """Calculate exact terminal rows occupied by a single line using Unicode cell width."""
    plain = _ANSI_STRIP_RE.sub("", line)
    if not plain:
        return 1
    return max(1, (cell_len(plain) + max(1, cols) - 1) // max(1, cols))
