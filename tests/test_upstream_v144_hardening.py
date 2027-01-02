"""Regression tests for upstream v1.4.4 hardening ported into the modular v1.5.14 architecture."""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from bridge import cli as cli_mod
from bridge import server as srv
from bridge.features import updater as updater_mod
from bridge.features.updater import APP_VERSION
from bridge.srv import ws_extension as ws_ext_mod

ROOT = Path(__file__).resolve().parent.parent


def test_version_synced_and_upstream_auto_updater_removed() -> None:
    assert APP_VERSION == "1.5.40"
    assert not hasattr(updater_mod, "check_for_updates")
    assert not hasattr(updater_mod, "run_safe_update")


def test_api_health_exposes_page_health_fields_and_health_changed_ws(monkeypatch) -> None:
    monkeypatch.setattr(ws_ext_mod, "initial_post_connect_sync", AsyncMock())
    srv.state.extensions.clear()

    with TestClient(srv.app) as client:
        r_off = client.get("/api/health")
        assert r_off.status_code == 200
        d_off = r_off.json()
        assert d_off["extension_connected"] is False
        assert d_off["editor_ready"] is False
        assert d_off["page_healthy"] is False
        assert d_off["page_issue"] == "offline"

        with client.websocket_connect(f"/ws/extension?token={srv.state.token}&profileId=default") as ws:
            ws.send_json(
                {
                    "type": "HELLO",
                    "version": "1.3.14-bridge",
                    "clientId": "ext_health_1",
                    "profileId": "default",
                    "url": "https://gemini.google.com/app",
                    "editorReady": True,
                    "pageHealthy": True,
                }
            )
            d_ok = client.get("/api/health").json()
            assert d_ok["extension_connected"] is True
            assert d_ok["editor_ready"] is True
            assert d_ok["page_healthy"] is True
            assert d_ok["page_issue"] == ""

            ws.send_json(
                {
                    "type": "HEALTH_CHANGED",
                    "url": "https://gemini.google.com/app",
                    "editorReady": True,
                    "pageHealthy": False,
                    "pageIssue": "sidebar_disconnected",
                    "pageIssueDetail": "Sidebar empty",
                }
            )
            d_bad = client.get("/api/health").json()
            assert d_bad["page_healthy"] is False
            assert d_bad["page_issue"] == "sidebar_disconnected"
            assert d_bad["page_issue_detail"] == "Sidebar empty"


def test_callback_rechecks_unhealthy_page_before_rejecting() -> None:
    fake_ext = srv.ExtensionConnection(
        ws=AsyncMock(),
        client_id="ext_recheck",
        profile_id=srv.state.active_profile_id(),
        url="https://gemini.google.com/app/aaaaaaaaaaaaaaaa",
        editor_ready=True,
        page_healthy=False,
        page_issue="sidebar_disconnected",
    )

    async def fake_send_ext_request(ext, payload, timeout_s=25.0):
        if payload.get("type") == "INSPECT_DOM":
            return {"type": "DOM_INSPECT_RESULT", "data": {"pageHealthy": True, "pageIssue": "", "editorFound": True, "url": ext.url}}
        return {"ok": True, "item": {"title": "Chat", "url": ext.url}}

    async def fake_exec(_ext, _prompt, _imgs, **_kw):
        yield {"kind": "delta", "text": "Recovered OK"}
        yield {"kind": "done", "final_text": "Recovered OK"}

    client = TestClient(srv.app)
    with (
        patch.object(srv.state, "get_active_extension", return_value=fake_ext),
        patch.object(srv.state, "send_ext_request", side_effect=fake_send_ext_request),
        patch.object(srv.state, "broadcast_companion", new=AsyncMock()),
        patch.object(srv, "execute_web_turn", side_effect=fake_exec),
    ):
        r = client.post(
            "/api/callback",
            headers={"x-goog-api-key": srv.state.token},
            json={"target": "aaaaaaaaaaaaaaaa", "message": "ping"},
        )
    assert r.status_code == 200
    assert r.json()["ok"] is True
    assert fake_ext.page_healthy is True


def test_cli_stream_plain_json_error_returns_nonzero(capsys) -> None:
    class FakeResp:
        status_code = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def iter_lines(self):
            yield 'data: ' + json.dumps(
                {
                    "candidates": [{"content": {"parts": [{"text": "Error text"}]}}],
                    "bridgeError": {"code": "send_failed", "error": "Gemini did not accept prompt"},
                }
            )

    fake_client = SimpleNamespace(stream=lambda *a, **kw: FakeResp())
    rc = cli_mod.stream_plain(fake_client, "http://127.0.0.1:18765", "tok", "hello", json_output=True)
    out = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert out["ok"] is False
    assert out["code"] == "send_failed"


def test_extension_v144_atomic_paste_and_sidebar_health_in_node() -> None:
    for rel in (
        "extension/src/content/bridge/dom-composer.js",
        "extension/src/content/bridge/dom-mode-health.js",
        "extension/src/content/bridge/dom-turn.js",
    ):
        chk = subprocess.run(["node", "--check", str(ROOT / rel)], capture_output=True, text=True)
        assert chk.returncode == 0, f"node --check failed for {rel}: {chk.stderr}"

    js_probe = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

// 1) Atomic paste path for long prompts (>3 lines or >300 chars)
let pasteEvents = 0;
let execCalls = 0;
const composerCtx = {
  Date,
  DataTransfer: class { constructor() { this.m = {}; } setData(k, v) { this.m[k] = v; } getData(k) { return this.m[k] || ''; } },
  ClipboardEvent: class { constructor(t, o) { this.type = t; this.clipboardData = o.clipboardData; } },
  InputEvent: class { constructor(t, o) { this.type = t; } },
  KeyboardEvent: class { constructor(t, o) { this.type = t; } },
  Event: class { constructor(t) { this.type = t; } },
  window: { getSelection: () => ({ removeAllRanges() {}, addRange() {} }) },
  document: {
    createRange: () => ({ selectNodeContents() {}, collapse() {} }),
    execCommand: () => { execCalls++; return true; },
  },
  __GWB_DOM__: { normText: (s) => String(s || '').trim(), sleep: async () => {} },
};
composerCtx.globalThis = composerCtx;
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), composerCtx);

const editor = {
  innerText: '',
  focus() {},
  dispatchEvent(ev) {
    if (ev.type === 'paste') { pasteEvents++; this.innerText += ev.clipboardData.getData('text/plain'); }
  },
};
composerCtx.__GWB_DOM__.insertTextAtCursor(editor, 'line1\nline2\nline3\nline4');
assert.equal(pasteEvents, 1, 'multi-line prompt >3 lines must use single atomic ClipboardEvent paste');
assert.equal(execCalls, 0, 'atomic paste must bypass per-line execCommand loop');

// 2) Sidebar disconnect detection & not_on_app_page & Chat/Task button safety
const healthCtx = {
  location: { hostname: 'gemini.google.com', pathname: '/customize/connectors', href: 'https://gemini.google.com/customize/connectors' },
  navigator: { onLine: true },
  document: { querySelector: () => null, querySelectorAll: () => [] },
  window: { getComputedStyle: () => ({ display: 'block', visibility: 'visible', opacity: '1' }) },
  Date,
  setInterval: () => ({ unref() {} }),
  __GWB_DOM__: {
    state: { activeTurn: null },
    normText: (s) => String(s || '').replace(/\s+/g, ' ').trim(),
    isVisible: () => true,
    isCssVisible: () => true,
    isReallyVisible: () => true,
    findEditor: () => ({}),
  },
};
healthCtx.globalThis = healthCtx;
vm.runInNewContext(fs.readFileSync(process.argv[2], 'utf8'), healthCtx);

const nonApp = healthCtx.__GWB_DOM__.detectPageHealthIssues({ now: Date.now() + 20000 });
assert.equal(nonApp.healthy, false);
assert.equal(nonApp.reason, 'not_on_app_page');

healthCtx.location.pathname = '/app';
healthCtx.location.href = 'https://gemini.google.com/app';
const convLink = {};
let showConvs = true;
const sidenav = {
  className: 'open',
  innerText: 'Recent',
  getAttribute: () => 'true',
  querySelectorAll: (sel) => (sel.includes('conversation') ? (showConvs ? [convLink] : []) : []),
};
healthCtx.document.querySelector = () => sidenav;
assert.equal(healthCtx.__GWB_DOM__.inspectSidebarHealth({ now: Date.now() + 20000 }).healthy, true);
showConvs = false;
const disc = healthCtx.__GWB_DOM__.inspectSidebarHealth({ now: Date.now() + 20000 });
assert.equal(disc.healthy, false);
assert.equal(disc.reason, 'sidebar_disconnected');

// Grace period suppresses false positive immediately after load
assert.equal(healthCtx.__GWB_DOM__.inspectSidebarHealth({ now: Date.now() }).healthy, true);
console.log('v144_node_probe OK');
"""
    res = subprocess.run(
        [
            "node",
            "-e",
            js_probe,
            str(ROOT / "extension/src/content/bridge/dom-composer.js"),
            str(ROOT / "extension/src/content/bridge/dom-mode-health.js"),
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert res.returncode == 0, f"v144 node probe failed:\n{res.stdout}\n{res.stderr}"


def test_stop_all_scripts_guard_active_cli_and_cli_passes_exclude_pids(tmp_path: Path, monkeypatch) -> None:
    stop_all_ps1 = (ROOT / "scripts" / "Stop-All.ps1").read_text(encoding="utf-8")
    stop_bridge_ps1 = (ROOT / "scripts" / "Stop-Bridge.ps1").read_text(encoding="utf-8")
    stop_cmd = (ROOT / "一键停止全部.cmd").read_text(encoding="utf-8")
    assert "$ExcludePids" in stop_all_ps1 and r"bridge\.cli" in stop_all_ps1
    assert "$ExcludePids" in stop_bridge_ps1 and r"bridge\.cli" in stop_bridge_ps1
    assert "-Force" in stop_cmd

    fake_root = tmp_path / "repo"
    fake_stop = fake_root / "scripts" / "Stop-All.ps1"
    fake_stop.parent.mkdir(parents=True)
    fake_stop.write_text("# noop\n", encoding="utf-8")
    monkeypatch.setattr(cli_mod, "PROJECT_ROOT", fake_root)
    monkeypatch.setattr(cli_mod, "_SHUTDOWN_DONE", False)
    monkeypatch.setattr(cli_mod.sys, "platform", "win32")

    seen_cmds: list[list[str]] = []
    monkeypatch.setattr(cli_mod.subprocess, "run", lambda cmd, **_kw: seen_cmds.append(list(cmd)))
    cli_mod.shutdown_all_processes()
    assert len(seen_cmds) == 1
    assert "-ExcludePids" in seen_cmds[0]
