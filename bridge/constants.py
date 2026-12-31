"""Shared zero-dependency constants and path helpers across CLI, TUI, and server."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

DEFAULT_HARD_WARN_TOKENS = 250000
VALID_PERMISSION_MODES = ("readonly", "ask", "auto")
AUTO_MODEL_NAMES = frozenset({"auto", "自动", "gemini auto"})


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
