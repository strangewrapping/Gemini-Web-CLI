"""ANSI/prompt_toolkit text wrapping, width fitting, and live Light/Dark retheming."""

from __future__ import annotations

import re
from typing import Dict, List, Optional

from prompt_toolkit.formatted_text import StyleAndTextTuples
from prompt_toolkit.utils import get_cwidth

from bridge.i18n import get_language

_OSC_STRIP_RE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_SGR_TOKEN_RE = re.compile(r"\x1b\[[0-9;]*m|.", re.DOTALL)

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


def format_think_badge(raw: str, *, is_en: Optional[bool] = None) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    head = s.split("—")[0].strip().lower()
    use_en = (get_language() == "en") if is_en is None else bool(is_en)
    if use_en:
        en_map = {
            "low": "Low", "低": "Low",
            "medium": "Med", "med": "Med", "中": "Med",
            "high": "High", "高": "High",
            "max": "Max", "最高": "Max",
            "minimal": "Min", "极简": "Min",
            "auto": "Auto", "自动": "Auto",
        }
        return en_map.get(head, s.split("—")[0].strip())
    zh_map = {
        "low": "低", "低": "低",
        "medium": "中", "med": "中", "中": "中",
        "high": "高", "高": "高",
        "max": "最高", "最高": "最高",
        "minimal": "极简", "极简": "极简",
        "auto": "自动", "自动": "自动",
    }
    return zh_map.get(head, s.split("—")[0].strip())


def sanitize_ansi_for_pt(raw: str) -> str:
    """Strip OSC sequences (e.g. OSC 8 hyperlinks) while keeping SGR true-color escapes."""
    if "\x1b]" in raw:
        raw = _OSC_STRIP_RE.sub("", raw)
    return raw.replace("\r", "")


def wrap_fragments(frags: StyleAndTextTuples, width: int) -> List[StyleAndTextTuples]:
    """Wrap a single logical line of (style, text) fragments to exact display width (CJK-safe)."""
    if width <= 1:
        return [frags or [("", "")]]
    if not frags:
        return [[("", "")]]

    rows: List[StyleAndTextTuples] = []
    cur: StyleAndTextTuples = []
    cur_w = 0

    for item in frags:
        style, text = item[0], item[1]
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


def fit_ansi_to_width(ansi_str: str, target_cols: int, bg_sgr: str, base_fg_sgr: str = "") -> str:
    """Clip/pad an ANSI-colored line to exact terminal columns while preserving card bg & base fg."""
    expanded = ansi_str.replace("\t", "    ")
    base_sgr = bg_sgr + base_fg_sgr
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
                if width == target_cols:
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
            r, g, b = int(low[1:3], 16), int(low[3:5], 16), int(low[5:7], 16)
            return f"#{min(255, 255 - r // 2):02x}{min(255, 255 - g // 2):02x}{min(255, 255 - b // 2):02x}"
        return low
    mapped = (_DARK_TO_LIGHT_BG if is_bg else _DARK_TO_LIGHT_FG).get(low)
    if mapped:
        return mapped
    lum = _hex_luma(low)
    if is_bg and lum < 0.25:
        return "#efece4"
    if not is_bg and lum > 0.68:
        r, g, b = int(low[1:3], 16), int(low[3:5], 16), int(low[5:7], 16)
        return f"#{max(0, r // 4):02x}{max(0, g // 4):02x}{max(0, b // 4):02x}"
    return low


def retheme_pt_style_str(style_str: str, target_theme: str) -> str:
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
