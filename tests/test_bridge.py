"""Unit tests for token estimation, prompt parsing, and attachment directives."""

from __future__ import annotations

import base64
from pathlib import Path

import pytest

from bridge.features.context_inject import expand_prompt_mentions
from bridge.gemini_sse import (
    estimate_tokens,
    extract_latest_user_turn,
    parse_img_directives,
    parse_slash_directive,
)

# 1x1 valid transparent PNG
TINY_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)


def test_token_estimation_and_directives(tmp_path: Path) -> None:
    assert estimate_tokens("hello world") >= 2
    assert estimate_tokens("你好世界") == 6

    img_dir = tmp_path / "dir with spaces"
    img_dir.mkdir()
    img1 = img_dir / "shot 1.png"
    img1.write_bytes(base64.b64decode(TINY_PNG_B64))
    img2 = tmp_path / "shot2.jpg"
    img2.write_bytes(b"\xff\xd8\xff\xd9")

    text = f'Describe @img:"{img1}" and @img:{img2} please'
    cleaned, imgs, errs = parse_img_directives(text)
    assert not errs
    assert len(imgs) == 2
    assert imgs[0]["mimeType"] == "image/png"
    assert imgs[1]["mimeType"] == "image/jpeg"
    assert "@img:" not in cleaned
    assert "Describe" in cleaned and "please" in cleaned

    assert parse_slash_directive("/status").command == "status"
    assert parse_slash_directive("/search latest python").command == "web"
    assert parse_slash_directive("/search latest python").arg == "latest python"
    assert parse_slash_directive("/raw 1+1").command == "raw"
    assert parse_slash_directive("/handoff continue task").command == "handoff"
    assert parse_slash_directive("/handoff continue task").arg == "continue task"
    assert parse_slash_directive("plain message").command is None


def test_user_image_directives_do_not_scan_attached_source(tmp_path: Path) -> None:
    screenshot = tmp_path / "shot.png"
    screenshot.write_bytes(base64.b64decode(TINY_PNG_B64))
    source = 'def help_text():\n    return "Use @img:missing.png to attach an image"\n'
    (tmp_path / "cli.py").write_text(source, encoding="utf-8")
    prompt = expand_prompt_mentions(
        f'@file:cli.py @img:"{screenshot}" 看一下这个', tmp_path
    ).prompt

    parsed = extract_latest_user_turn(
        {"contents": [{"role": "user", "parts": [{"text": prompt}]}]}
    )

    assert parsed.image_errors == []
    assert [image["filename"] for image in parsed.images] == ["shot.png"]
    assert parsed.text.startswith("`cli.py` 看一下这个\n")
    assert source in parsed.text.replace("\r\n", "\n")


def test_unknown_home_user_in_attachment_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    unknown_home = "~gemini_bridge_test_nonexistent_user"
    literal_home = tmp_path / unknown_home
    literal_home.mkdir()
    (literal_home / "source.py").write_text("local relative file", encoding="utf-8")
    (literal_home / "image.png").write_bytes(base64.b64decode(TINY_PNG_B64))
    file_prompt = f"Read @file:{unknown_home}/source.py"
    result = expand_prompt_mentions(file_prompt, tmp_path)
    assert result.prompt == file_prompt
    assert len(result.warnings) == 1
    assert unknown_home in result.warnings[0] and (
        "not found" in result.warnings[0] or "未找到" in result.warnings[0]
    )

    cleaned, images, errors = parse_img_directives(f"Read @img:{unknown_home}/image.png")
    assert cleaned == "Read"
    assert images == []
    assert errors == [f"Image not found: `{unknown_home}/image.png`"]


def test_drop_tools_and_extract_last_user() -> None:
    body = {
        "tools": [{"functionDeclarations": [{"name": "shell", "description": "x" * 2000}]}],
        "systemInstruction": {"parts": [{"text": "Huge system prompt"}]},
        "contents": [
            {"role": "user", "parts": [{"text": "earlier message"}]},
            {"role": "model", "parts": [{"text": "earlier reply"}]},
            {"role": "user", "parts": [{"text": "latest prompt"}]},
        ],
    }
    parsed = extract_latest_user_turn(body)
    assert parsed.text == "latest prompt"
    assert parsed.dropped_bytes > 2000

    # Verify agy CLI <USER_REQUEST> envelope unwrapping
    agy_wrapped = {
        "contents": [
            {
                "role": "user",
                "parts": [
                    {
                        "text": (
                            "<USER_REQUEST>\n/status\n</USER_REQUEST>\n"
                            "<ADDITIONAL_METADATA>\nThe current local time is: 2026-11-28.\n</ADDITIONAL_METADATA>\n"
                            "<USER_SETTINGS_CHANGE>\nModel Selection changed.\n</USER_SETTINGS_CHANGE>"
                        )
                    }
                ],
            }
        ]
    }
    parsed_wrapped = extract_latest_user_turn(agy_wrapped)
    assert parsed_wrapped.text == "/status"
    assert parsed_wrapped.is_agy_aux_request is False
    assert parse_slash_directive(parsed_wrapped.text).command == "status"

    # Verify agy CLI internal background title/summary request is detected & short-circuited
    agy_aux = {
        "systemInstruction": {"parts": [{"text": "S" * 30000}]},
        "contents": [
            {
                "role": "user",
                "parts": [{"text": "The following is a conversation to summarize for a short title."}],
            }
        ],
    }
    parsed_aux = extract_latest_user_turn(agy_aux)
    assert parsed_aux.is_agy_aux_request is True


def test_external_client_context_and_function_response_preserved() -> None:
    body = {
        "systemInstruction": {"parts": [{"text": "Workspace is D:/my-app. Always use TypeScript."}]},
        "contents": [
            {"role": "user", "parts": [{"text": "Read package.json"}]},
            {"role": "model", "parts": [{"text": "I checked package.json, React 19 is installed."}]},
            {
                "role": "user",
                "parts": [
                    {"functionResponse": {"name": "read_file", "response": {"content": "{\"name\":\"demo\"}"}}},
                    {"text": "Now add a build script."},
                ],
            },
        ],
    }
    parsed = extract_latest_user_turn(body)
    assert "Workspace is D:/my-app" in parsed.system_text
    assert "React 19 is installed" in parsed.history_text
    assert parsed.history_turns == 2
    assert "read_file" in parsed.text
    assert "Now add a build script." in parsed.text

    # Giant >24KB agy-style systemInstruction is still skipped to avoid bloating Gemini Web
    giant_body = {
        "systemInstruction": {"parts": [{"text": "X" * 30000}]},
        "contents": [{"role": "user", "parts": [{"text": "hi"}]}],
    }
    assert extract_latest_user_turn(giant_body).system_text == ""
