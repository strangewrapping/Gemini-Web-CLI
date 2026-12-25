"""Shared pytest fixtures preventing tests from mutating real user logs/state files."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _isolate_bridge_runtime_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Redirect runtime log/state paths on bridge.server so tests never pollute real user files."""
    srv = sys.modules.get("bridge.server")
    if srv is None:
        return
    logs_dir = tmp_path / "_test_logs"
    logs_dir.mkdir(exist_ok=True)
    monkeypatch.setattr(srv, "LAST_SESSION_PATH", logs_dir / "last_session.json", raising=False)
    monkeypatch.setattr(srv, "PENDING_HANDOFF_PATH", logs_dir / "pending_handoff.json", raising=False)
    monkeypatch.setattr(srv, "USAGE_LEDGER_PATH", logs_dir / "usage.jsonl", raising=False)
