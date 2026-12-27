"""Shared pytest fixtures preventing tests from mutating real user logs/state files."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _isolate_bridge_runtime_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Redirect runtime log/state/config paths and isolate i18n from host config/env."""
    from bridge import i18n

    monkeypatch.delenv("GWB_LANG", raising=False)
    orig_read_cfg_lang = i18n._read_config_json_language

    def _isolated_cfg_lang() -> str | None:
        if os.environ.get("GEMINI_BRIDGE_ROOT"):
            return orig_read_cfg_lang()
        return None

    monkeypatch.setattr(i18n, "_read_config_json_language", _isolated_cfg_lang)
    i18n.reset_language()

    srv = sys.modules.get("bridge.server")
    if srv is not None:
        logs_dir = tmp_path / "_test_logs"
        logs_dir.mkdir(exist_ok=True)
        monkeypatch.setattr(srv, "LAST_SESSION_PATH", logs_dir / "last_session.json", raising=False)
        monkeypatch.setattr(srv, "PENDING_HANDOFF_PATH", logs_dir / "pending_handoff.json", raising=False)
        monkeypatch.setattr(srv, "USAGE_LEDGER_PATH", logs_dir / "usage.jsonl", raising=False)
        monkeypatch.setattr(srv, "CONFIG_PATH", logs_dir / "config.json", raising=False)

    yield
    i18n.reset_language()
