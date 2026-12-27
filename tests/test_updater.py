"""Unit tests for semver comparison, extension version checks, and /reload hot-reload."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient
from rich.console import Console

from bridge import cli as cli_mod
from bridge import server as srv
from bridge.features import get_v11_slash_commands
from bridge.features.router import FeatureRouter
from bridge.features.updater import (
    MIN_EXTENSION_VERSION,
    is_extension_outdated,
    is_newer_version,
    parse_semver,
)


def test_semver_parsing_and_comparison() -> None:
    assert parse_semver("v1.5.14") == (1, 5, 14)
    assert parse_semver("1.3.14-bridge") == (1, 3, 14)
    assert parse_semver("") == ()
    assert is_newer_version("v1.5.15", "1.5.14") is True
    assert is_newer_version("v1.5.14", "1.5.14") is False
    assert is_newer_version("v1.2.9", "1.5.14") is False
    assert is_newer_version("v2.0.0", "1.9.9") is True

    assert is_extension_outdated("1.3.3-bridge", "1.3.14") is True
    assert is_extension_outdated("1.3.14-bridge", "1.3.14") is False
    assert is_extension_outdated("1.4.0-bridge", "1.3.14") is False
    assert is_extension_outdated("", "1.3.14") is False


def test_banner_only_warns_extension_version_and_update_command_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli_mod, "PROJECT_ROOT", tmp_path)
    assert all(cmd != "/update" for cmd, _ in get_v11_slash_commands())

    console = Console(record=True)
    fake_state = {
        "ok": True,
        "active_profile": "default",
        "extension_connected": True,
        "extension": {"active_model": "Neon", "version": "1.3.3-bridge", "chat_mode": "Chat"},
        "config": {"gemini_mode": "chat"},
        "session": {"turn_count": 0},
    }
    cli_mod.print_banner(console, "http://127.0.0.1:18765", fake_state)
    rendered = console.export_text()
    assert "/update" not in rendered
    assert "1.3.3-bridge" in rendered
    assert f"v{MIN_EXTENSION_VERSION}" in rendered

    router = FeatureRouter(project_root=tmp_path, cwd=tmp_path)
    console2 = Console(record=True)
    handled, prompt = router.handle_command(
        "/update",
        console2,
        None,  # type: ignore[arg-type]
        "http://127.0.0.1:18765",
        lambda _p: (0, ""),
        lambda: {},
    )
    assert handled is False
    assert prompt is None


def test_api_extension_reload_and_cli_reload_command(tmp_path: Path) -> None:
    srv.state.extensions.clear()
    token = srv.state.token

    with TestClient(srv.app) as client:
        r_off = client.post("/api/extension/reload")
        assert r_off.status_code == 503

        reloaded_event = threading.Event()
        ws_url = f"/ws/extension?token={token}&profileId={srv.state.active_profile_id()}"

        def mock_ext_lifecycle() -> None:
            with client.websocket_connect(ws_url) as ws1:
                ws1.send_json(
                    {
                        "type": "HELLO",
                        "clientId": "ext_old_1",
                        "version": "1.3.3-bridge",
                        "profileId": srv.state.active_profile_id(),
                    }
                )
                msg = ws1.receive_json()
                assert msg["type"] == "RELOAD_EXTENSION"
                ws1.send_json({"type": "RELOAD_ACK", "requestId": msg["requestId"], "ok": True})
            time.sleep(0.05)
            with client.websocket_connect(ws_url) as ws2:
                ws2.send_json(
                    {
                        "type": "HELLO",
                        "clientId": "ext_new_2",
                        "version": f"{MIN_EXTENSION_VERSION}-bridge",
                        "profileId": srv.state.active_profile_id(),
                    }
                )
                reloaded_event.wait(timeout=5.0)

        t = threading.Thread(target=mock_ext_lifecycle, daemon=True)
        t.start()
        deadline = time.time() + 3.0
        while time.time() < deadline:
            ext = srv.state.get_active_extension()
            if ext and ext.version == "1.3.3-bridge":
                break
            time.sleep(0.05)

        r_rel = client.post("/api/extension/reload")
        reloaded_event.set()
        t.join(timeout=3.0)

        assert r_rel.status_code == 200
        body = r_rel.json()
        assert body["ok"] is True
        assert body["reloaded"] is True
        assert body["reconnected"] is True
        assert body["old_version"] == "1.3.3-bridge"
        assert body["new_version"] == f"{MIN_EXTENSION_VERSION}-bridge"
        assert body["extension_outdated"] is False

    class FakeResp:
        status_code = 200

        def json(self) -> Dict[str, Any]:
            return {
                "ok": True,
                "reloaded": True,
                "reconnected": True,
                "old_version": "1.3.3-bridge",
                "new_version": f"{MIN_EXTENSION_VERSION}-bridge",
            }

    class FakeClient:
        def post(self, url: str, timeout: float = 18.0) -> FakeResp:
            assert url.endswith("/api/extension/reload")
            return FakeResp()

    router = FeatureRouter(project_root=tmp_path, cwd=tmp_path)
    console3 = Console(record=True)
    handled, prompt = router.handle_command(
        "/reload",
        console3,
        FakeClient(),  # type: ignore[arg-type]
        "http://127.0.0.1:18765",
        lambda _p: (0, ""),
        lambda: {},
    )
    assert handled is True
    assert prompt is None
    out_txt = console3.export_text()
    assert "1.3.3-bridge" in out_txt
    assert f"{MIN_EXTENSION_VERSION}-bridge" in out_txt
