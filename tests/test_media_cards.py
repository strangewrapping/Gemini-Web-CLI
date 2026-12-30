"""Regression tests for terminal image preview rendering, file download cards, and media routes."""

from __future__ import annotations

import base64
import json
import struct
import threading
import zlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from prompt_toolkit.data_structures import Point
from prompt_toolkit.mouse_events import MouseButton, MouseEvent, MouseEventType

from bridge import server as srv
from bridge.srv import ws_extension as ws_ext_mod
from bridge.tui import media_cards as media_cards_mod
from bridge.tui.image_render import render_image_to_halfblocks
from bridge.tui.media_cards import emit_file_download_card, emit_image_preview_card
from bridge.tui.transcript import TranscriptControl


def _make_png(width: int, height: int, rgba_fn) -> bytes:
    """Create a valid RGBA PNG in pure stdlib Python for testing."""
    def chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    raw_rows = bytearray()
    for y in range(height):
        raw_rows.append(0)  # filter None
        for x in range(width):
            r, g, b, a = rgba_fn(x, y)
            raw_rows.extend((r, g, b, a))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(bytes(raw_rows)))
        + chunk(b"IEND", b"")
    )


def _make_fake_sess(theme: str = "dark") -> Any:
    tr = TranscriptControl(on_change=lambda: None)
    tr._last_width = 92
    toasts: List[str] = []
    cli_mod = SimpleNamespace(get_ui_theme=lambda: theme)
    return SimpleNamespace(
        transcript=tr,
        cli_mod=cli_mod,
        base_url="http://127.0.0.1:18765",
        show_toast=lambda msg, duration_s=2.6: toasts.append(msg),
        invalidate=lambda: None,
        toasts=toasts,
    )


def test_stdlib_png_and_preview_rgb_render_truecolor_halfblocks(tmp_path: Path) -> None:
    png_bytes = _make_png(16, 12, lambda x, y: (240, 60, 80, 255) if y < 6 else (40, 180, 250, 255))
    img_path = tmp_path / "demo.png"
    img_path.write_bytes(png_bytes)

    lines, ow, oh = render_image_to_halfblocks(img_path, max_cols=16, max_rows=8)
    assert (ow, oh) == (16, 12)
    assert len(lines) == 6
    assert any("38;2;240;60;80" in ln for ln in lines[:3])
    assert any("38;2;40;180;250" in ln for ln in lines[3:])

    # Pre-decoded RGB preview payload (e.g. WebP from Chrome OffscreenCanvas)
    rgb = bytes([10, 200, 30] * (8 * 4))
    p_lines, pow_, poh_ = render_image_to_halfblocks(
        None,
        max_cols=16,
        max_rows=6,
        preview_rgb={"w": 8, "h": 4, "origW": 800, "origH": 400, "rgbBase64": base64.b64encode(rgb).decode("ascii")},
    )
    assert (pow_, poh_) == (800, 400)
    assert len(p_lines) == 2
    assert "38;2;10;200;30" in p_lines[0]


def test_image_and_file_cards_render_and_register_clickable_actions(tmp_path: Path) -> None:
    img_path = tmp_path / "chart.png"
    img_path.write_bytes(_make_png(12, 8, lambda _x, _y: (120, 80, 220, 255)))
    sess = _make_fake_sess("dark")

    img_bid = emit_image_preview_card(sess, {"path": str(img_path), "alt": ", 销售趋势图", "size_bytes": img_path.stat().st_size})
    assert img_bid.startswith("media_img_")
    # Header row registers 2 clickable actions ([↗], [↓]) and footer row registers 3 (expand, [↗] 看原图, [↓] 存至下载)
    action_lists = list(sess.transcript._line_actions.values())
    assert any(len(acts) == 2 for acts in action_lists)
    assert any(len(acts) == 3 for acts in action_lists)
    hdr_text = "\n".join("".join(txt for _, txt in ln) for ln in sess.transcript._logical_lines)
    assert ", 销售趋势图" not in hdr_text and "销售趋势图" in hdr_text

    file_bid = emit_file_download_card(
        sess,
        {
            "filename": "季度汇报.pptx",
            "ext": ".pptx",
            "url": "https://storage.googleapis.com/demo/report.pptx",
            "size_text": "14.2 MB",
            "source_type": "url",
        },
    )
    assert file_bid.startswith("media_file_")
    # Switching theme must preserve pixel rows (media_ exempt from fg/bg color mangling) and re-render cleanly
    sess.cli_mod.get_ui_theme = lambda: "light"
    sess.transcript.retheme("light")
    all_text = "\n".join("".join(txt for _, txt in ln) for ln in sess.transcript._logical_lines)
    assert "季度汇报.pptx" in all_text
    assert "PP" in all_text
    assert "[↓ 下载]" in all_text


def _click_transcript_char(tr: TranscriptControl, row_idx: int, char_idx: int) -> None:
    """Simulate a real prompt_toolkit left click using Window.mouse_handler() character indices."""
    tr.create_content(tr.last_width, 40)
    view_y = row_idx - tr._scroll_top
    for ev_type in (MouseEventType.MOUSE_DOWN, MouseEventType.MOUSE_UP):
        tr.mouse_handler(
            MouseEvent(
                position=Point(x=char_idx, y=view_y),
                event_type=ev_type,
                button=MouseButton.LEFT,
                modifiers=frozenset(),
            )
        )


def test_cjk_card_button_clicks_match_prompt_toolkit_char_indices(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sess = _make_fake_sess("light")
    sess.transcript._last_width = 120
    calls: List[tuple[str, Dict[str, Any]]] = []
    done_ev = threading.Event()
    saved_mp4 = tmp_path / "3_演示视频_MoviePick-Lite真实使用演示.mp4"
    saved_mp4.write_bytes(b"mp4data")

    def fake_post(_sess: Any, endpoint: str, payload: Dict[str, Any], _timeout: float):
        calls.append((endpoint, dict(payload)))
        done_ev.set()
        if endpoint == "/api/media/download-remote":
            return 200, {"ok": True, "local_path": str(saved_mp4), "size_bytes": 7}
        if endpoint == "/api/media/save-to-downloads":
            return 200, {"ok": True, "saved_path": str(tmp_path / "saved.png")}
        return 200, {"ok": True}

    monkeypatch.setattr(media_cards_mod, "_post_media_api", fake_post)

    # 1) File download card with 10 CJK chars in filename: [↓ 下载] must fire on exact char index
    emit_file_download_card(
        sess,
        {
            "filename": "3_演示视频_MoviePick-Lite真实使用演示.mp4",
            "ext": ".mp4",
            "url": "https://storage.googleapis.com/demo/demo.mp4",
            "source_type": "url",
        },
    )
    plain_rows = ["".join(txt for _, txt in ln) for ln in sess.transcript._logical_lines]
    file_row_idx = next(i for i, txt in enumerate(plain_rows) if "[↓ 下载]" in txt)
    btn_char_idx = plain_rows[file_row_idx].rfind("[↓ 下载]")
    assert btn_char_idx >= 0
    # Click right on the Chinese char '下' inside '[↓ 下载]'
    _click_transcript_char(sess.transcript, file_row_idx, btn_char_idx + 3)
    assert done_ev.wait(timeout=3.0), "Clicking [↓ 下载] on CJK filename did not trigger download!"
    assert calls[0][0] == "/api/media/download-remote"
    assert calls[0][1]["url"] == "https://storage.googleapis.com/demo/demo.mp4"

    # 2) Image preview card with CJK alt: header [↗]/[↓] and footer [↗] 看原图 / [↓] 存至下载 must all hit
    img_path = tmp_path / "chart.png"
    img_path.write_bytes(_make_png(8, 6, lambda _x, _y: (80, 160, 240, 255)))
    emit_image_preview_card(sess, {"path": str(img_path), "alt": "销售趋势图", "size_bytes": img_path.stat().st_size})
    plain_rows = ["".join(txt for _, txt in ln) for ln in sess.transcript._logical_lines]
    hdr_idx = next(i for i, txt in enumerate(plain_rows) if "销售趋势图" in txt and "[↗]" in txt)
    foot_idx = next(i for i, txt in enumerate(plain_rows) if "[↗] 看原图" in txt and "[↓] 存至下载" in txt)

    done_ev.clear()
    _click_transcript_char(sess.transcript, hdr_idx, plain_rows[hdr_idx].rfind("[↗]") + 1)
    assert done_ev.wait(timeout=3.0), "Header [↗] did not trigger open-path!"
    assert calls[-1][0] == "/api/media/open-path"

    done_ev.clear()
    _click_transcript_char(sess.transcript, foot_idx, plain_rows[foot_idx].find("[↗] 看原图") + 4)
    assert done_ev.wait(timeout=3.0), "Footer [↗] 看原图 did not trigger open-path!"
    assert calls[-1][0] == "/api/media/open-path"

    done_ev.clear()
    _click_transcript_char(sess.transcript, foot_idx, plain_rows[foot_idx].find("[↓] 存至下载") + 4)
    assert done_ev.wait(timeout=3.0), "Footer [↓] 存至下载 did not trigger save-to-downloads!"
    assert calls[-1][0] == "/api/media/save-to-downloads"

    assert media_cards_mod._api_error_text(503, {"detail": "Extension not connected."}) == "Extension not connected."


def test_sse_emits_media_and_file_output_and_media_routes_work(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(srv, "HANDOFFS_DIR", tmp_path / "handoffs")
    monkeypatch.setattr(srv, "USAGE_LEDGER_PATH", tmp_path / "usage.jsonl")
    monkeypatch.setattr(ws_ext_mod, "initial_post_connect_sync", AsyncMock())
    (tmp_path / "handoffs").mkdir()
    media_dir = tmp_path / "media"
    dl_dir = tmp_path / "Downloads"
    dl_dir.mkdir()
    monkeypatch.setattr(srv.state, "media_store", srv.MediaStore(media_dir))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    srv.state.session.reset()
    srv.state.extensions.clear()

    png_b64 = base64.b64encode(_make_png(4, 4, lambda _x, _y: (255, 0, 0, 255))).decode("ascii")
    token = srv.state.token
    headers = {"x-goog-api-key": token}
    dl_commands: List[Dict[str, Any]] = []

    with TestClient(srv.app) as client:
        with client.websocket_connect(f"/ws/extension?token={token}&profileId=default") as ws:
            ws.send_json(
                {
                    "type": "HELLO",
                    "version": "1.3.14-bridge",
                    "clientId": "mock_media",
                    "profileId": "default",
                    "tabId": 55,
                    "url": "https://gemini.google.com/app",
                    "activeModel": "Neon",
                    "editorReady": True,
                }
            )
            assert client.get("/api/health").json()["extension_connected"] is True

            def responder() -> None:
                # 1) Turn producing both image and downloadable PDF
                cmd1 = ws.receive_json()
                tid = cmd1["turnId"]
                ws.send_json({"type": "STREAM_DELTA", "turnId": tid, "delta": "Here are your outputs."})
                ws.send_json(
                    {
                        "type": "OUTPUT_IMAGES",
                        "turnId": tid,
                        "images": [{"mimeType": "image/png", "dataBase64": png_b64, "alt": "Red Box", "width": 4, "height": 4}],
                    }
                )
                ws.send_json(
                    {
                        "type": "OUTPUT_FILES",
                        "turnId": tid,
                        "files": [
                            {
                                "fileId": "gwb_file_1",
                                "filename": "report.pdf",
                                "ext": ".pdf",
                                "mimeType": "application/pdf",
                                "url": "https://storage.googleapis.com/demo/report.pdf",
                                "sizeText": "5.2 MB",
                                "sourceType": "url",
                            }
                        ],
                    }
                )
                ws.send_json({"type": "TURN_DONE", "turnId": tid, "finalText": "Here are your outputs.", "toolCards": 0})

                # 2) Direct remote download request using bound URL
                cmd2 = ws.receive_json()
                dl_commands.append(cmd2)
                saved_pdf = dl_dir / "report.pdf"
                saved_pdf.write_bytes(b"%PDF-1.4 mock content")
                ws.send_json(
                    {
                        "type": "DOWNLOAD_FILE_RESULT",
                        "requestId": cmd2["requestId"],
                        "ok": True,
                        "localPath": str(saved_pdf),
                        "sizeBytes": saved_pdf.stat().st_size,
                    }
                )

            t = threading.Thread(target=responder)
            t.start()
            r_sse = client.post(
                "/v1beta/models/gemini-web:streamGenerateContent?alt=sse",
                headers=headers,
                json={"contents": [{"role": "user", "parts": [{"text": "generate chart and pdf"}]}]},
            )
            assert r_sse.status_code == 200
            frames = [json.loads(ln[6:]) for ln in r_sse.text.splitlines() if ln.startswith("data: ")]
            media_evs = [f["bridgeEvent"] for f in frames if isinstance(f.get("bridgeEvent"), dict) and f["bridgeEvent"].get("type") == "MEDIA_OUTPUT"]
            file_evs = [f["bridgeEvent"] for f in frames if isinstance(f.get("bridgeEvent"), dict) and f["bridgeEvent"].get("type") == "FILE_OUTPUT"]
            assert len(media_evs) == 1 and media_evs[0]["items"][0]["alt"] == "Red Box"
            assert len(file_evs) == 1 and file_evs[0]["items"][0]["url"] == "https://storage.googleapis.com/demo/report.pdf"

            # Save generated image to ~/Downloads
            img_saved_path = media_evs[0]["items"][0]["path"]
            r_save = client.post("/api/media/save-to-downloads", json={"path": img_saved_path, "filename": "red_box.png"})
            assert r_save.status_code == 200 and r_save.json()["ok"] is True
            assert Path(r_save.json()["saved_path"]).is_file()

            # Trigger bound-URL remote download via extension
            r_dl = client.post(
                "/api/media/download-remote",
                json={
                    "url": "https://storage.googleapis.com/demo/report.pdf",
                    "filename": "report.pdf",
                    "source_type": "url",
                },
            )
            t.join(timeout=5)
            assert r_dl.status_code == 200 and r_dl.json()["ok"] is True
            assert Path(r_dl.json()["local_path"]).name == "report.pdf"
            assert dl_commands[0]["type"] == "DOWNLOAD_FILE"
            assert dl_commands[0]["url"] == "https://storage.googleapis.com/demo/report.pdf"
