"""Shared zero-dependency constants and path helpers across CLI, TUI, and server."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Optional

DEFAULT_HARD_WARN_TOKENS = 250000
MIN_HARD_WARN_TOKENS = 100000
MAX_HARD_WARN_TOKENS = 1000000
CONTEXT_WINDOW_PRESETS = (250000, 500000, 1000000)
VALID_PERMISSION_MODES = ("readonly", "ask", "auto")
AUTO_MODEL_NAMES = frozenset({"auto", "自动", "gemini auto"})

_WINDOW_ALIAS_MAP = {
    "eco": 250000,
    "save": 250000,
    "省配额": 250000,
    "balanced": 500000,
    "pro": 500000,
    "均衡": 500000,
    "max": 1000000,
    "full": 1000000,
    "ultra": 1000000,
    "极限": 1000000,
}


def compute_soft_warn_tokens(hard_tokens: int) -> int:
    return max(60000, int(round(int(hard_tokens) * 0.48)))


def parse_context_window_tokens(raw: object) -> Optional[int]:
    """Parse values like '250k', '500k', '1m', 'pro', or 500000 into clamped token count."""
    if isinstance(raw, bool) or raw is None:
        return None
    if isinstance(raw, (int, float)):
        val = int(round(raw))
    else:
        s = str(raw).strip().lower().replace(",", "").replace("_", "")
        if not s:
            return None
        if s in _WINDOW_ALIAS_MAP:
            return _WINDOW_ALIAS_MAP[s]
        m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([km])?", s)
        if not m:
            return None
        num = float(m.group(1))
        unit = m.group(2) or ""
        if unit == "m":
            val = int(round(num * 1000000))
        elif unit == "k":
            val = int(round(num * 1000))
        else:
            val = int(round(num))
    return max(MIN_HARD_WARN_TOKENS, min(MAX_HARD_WARN_TOKENS, val))


def is_auto_model_name(name: str) -> bool:
    return str(name or "").strip().lower() in AUTO_MODEL_NAMES


def get_lsm_standalone_root(*, respect_pytest: bool = False) -> Optional[Path]:
    """Resolve optional standalone LSM directory via LSM_STANDALONE_ROOT or default path."""
    env_root = os.environ.get("LSM_STANDALONE_ROOT", "").strip()
    if env_root:
        return Path(env_root)
    if respect_pytest and os.environ.get("PYTEST_CURRENT_TEST"):
        return None
    return Path(r"D:\LSM-Standalone")
