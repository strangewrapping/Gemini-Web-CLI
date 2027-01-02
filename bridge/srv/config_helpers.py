"""Config persistence, guarded-MCP / lifecycle request parsing, and status Markdown formatters."""

from __future__ import annotations

import base64
import json
import logging
import re
import secrets
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import HTTPException

from bridge.constants import DEFAULT_HARD_WARN_TOKENS
from bridge.media_store import (
    ALLOWED_MEDIA_MIMES as _ALLOWED_INLINE_MEDIA_MIMES,
    ALLOWED_VIDEO_MIMES as _ALLOWED_INLINE_VIDEO_MIMES,
    MAX_INLINE_IMAGE_BYTES as _MAX_INLINE_IMAGE_BYTES,
    MAX_LOCAL_VIDEO_BYTES as _MAX_INLINE_VIDEO_BYTES,
    MAX_TURN_TOTAL_MEDIA_BYTES as _MAX_TURN_TOTAL_MEDIA_BYTES,
    estimate_base64_decoded_bytes as _estimate_base64_decoded_bytes,
    normalize_media_mime as _normalize_media_mime,
)

logger = logging.getLogger("gemini_bridge")

_MAX_INLINE_IMAGES = 4  # Guarded MCP x_inline_images contract (U8.3)
_GUARDED_MCP_KEYS = frozenset({
    "x_guarded_mcp", "x_mcp_prefix", "x_allow_local_attachments", "x_require_existing_tab",
    "x_new_chat", "x_expected_profile", "x_request_id", "x_preferred_mode", "x_inline_images",
})
_CONV_ID_RE = re.compile(r"/app/([a-zA-Z0-9_-]{6,})(?:[/?#]|$)")
_RESERVED_APP_SEGMENTS = frozenset({"settings", "usage", "download"})


def _srv_attr(name: str, default: Any) -> Any:
    mod = sys.modules.get("bridge.server")
    return getattr(mod, name, default) if mod is not None else default


def _srv_path(attr: str, fallback: Path) -> Path:
    val = _srv_attr(attr, None)
    return Path(val) if val is not None else fallback


def load_or_create_token(secrets_path: Optional[Path] = None) -> str:
    sp = secrets_path or _srv_attr("SECRETS_PATH", Path("secrets.json"))
    if sp.exists():
        try:
            data = json.loads(sp.read_text(encoding="utf-8"))
            tok = data.get("bridge_token")
            if isinstance(tok, str) and tok.strip():
                return tok.strip()
        except Exception:
            pass
    tok = "gwb_" + secrets.token_urlsafe(32)
    sp.write_text(json.dumps({"bridge_token": tok}, indent=2) + "\n", encoding="utf-8")
    return tok


def load_config(config_path: Optional[Path] = None, profiles_dir: Optional[Path] = None) -> Dict[str, Any]:
    cp = config_path or _srv_attr("CONFIG_PATH", Path("config.json"))
    pdir = profiles_dir or _srv_attr("PROFILES_DIR", Path("profiles"))
    if cp.exists():
        try:
            return json.loads(cp.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("Failed to parse config.json, using defaults: %s", exc)
    return {
        "host": "127.0.0.1",
        "port": 18765,
        "profiles": {
            "root_dir": str(pdir),
            "active": "default",
            "items": {"default": {"label": "Main Account", "mcp_app_name": "Local Shell Mcp", "chip_query": "Local"}},
        },
        "mcp_prefix": {
            "mode": "smart",
            "app_name": "Local Shell Mcp",
            "chip_query": "Local",
            "trigger_chip": True,
            "fallback_plain_prefix": "@Local Shell Mcp ",
            "extra_prefix": "",
            "extra_prefix_scope": "first_turn",
            "smart_idle_ttl_s": 3600,
            "auto_retry_on_disconnect": True,
        },
        "media": {"auto_open_image": False, "min_capture_px": 128},
        "auto_vision": {
            "enabled": True,
            "auto_interrupt": True,
            "max_hops": 3,
            "collect_window_s": 1.2,
            "extra_roots": [],
        },
        "stream": {"settle_ms": 1000, "turn_timeout_s": 600},
        "context_guard": {
            "soft_warn_turns": 30,
            "soft_warn_tokens": 120000,
            "hard_warn_turns": 60,
            "hard_warn_tokens": DEFAULT_HARD_WARN_TOKENS,
            "est_tokens_per_tool_card": 2000,
            "auto_handoff": True,
            "auto_handoff_threshold_pct": 60,
            "retain_recent_pct": 15,
            "archive_old_chat": True,
            "delete_old_chat_after_handoff": False,
            "auto_resume_last_chat": True,
            "handoff_prompt": (
                "请将本会话中“较早的历史上下文”压缩为一份高保真交接摘要（控制在 1000 词以内，使用中文）："
                "1) 核心目标与硬性约束；2) 已完成的改动与已验证事实（保留精确文件路径、函数/类名、命令、端口与配置键）；"
                "3) 关键设计决策与踩过的坑；4) 当前未解决问题与待办事项。"
                "注意：最近几轮原文将由系统自动原样附带，无需逐字复述最近一两轮细节；严禁调用任何工具。"
            ),
        },
    }


def save_config(cfg: Dict[str, Any], config_path: Optional[Path] = None) -> None:
    cp = config_path or _srv_attr("CONFIG_PATH", Path("config.json"))
    cp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def persist_config(cfg: Dict[str, Any]) -> None:
    """Invoke bridge.server.save_config dynamically so test monkeypatches intercept writes."""
    fn = _srv_attr("save_config", save_config)
    fn(cfg)


def _extract_conv_id(url: str) -> str:
    m = _CONV_ID_RE.search(str(url or ""))
    if not m:
        return ""
    cid = m.group(1)
    return "" if cid in _RESERVED_APP_SEGMENTS else cid


def _sanitize_title_text(raw: str, max_len: int = 48) -> str:
    cleaned = re.sub(r"[\r\n\t\x00-\x1f\x7f]+", " ", str(raw or "")).strip()
    return re.sub(r"\s{2,}", " ", cleaned)[:max_len].strip()


def _format_title_prefix(title_prefix: str = "", caller: str = "") -> str:
    pref = _sanitize_title_text(title_prefix, max_len=48)
    if pref:
        return pref
    cal = _sanitize_title_text(caller, max_len=40)
    if not cal:
        return ""
    return cal[:48] if (cal.startswith("[") and cal.endswith("]")) else f"[CLI-{cal}]"[:48]


def _map_bridge_error_code(code: str, error_msg: str) -> str:
    low_code = (code or "").strip().lower()
    low_msg = (error_msg or "").strip().lower()
    if low_code in {"no_tab", "offline", "ws_disconnected", "no_editor"} or "no https://gemini.google.com tab" in low_msg:
        return "no_tab" if low_code == "no_tab" or "no https://gemini.google.com tab" in low_msg else "offline"
    if low_code in {"busy", "composer_dirty"}:
        return low_code
    if low_code in {"rate_limited", "quota_exceeded"} or "rate limit" in low_msg or "quota" in low_msg:
        return "rate_limited"
    if low_code in {"relogin_required", "auth_required"} or "sign in" in low_msg or "login" in low_msg:
        return "relogin_required"
    return low_code or "turn_error"


def _parse_guarded_mcp_options(body: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Strictly parse and validate optional U8.1a guarded MCP control fields."""
    if not isinstance(body, dict) or not any(k in body for k in _GUARDED_MCP_KEYS):
        return None

    def _strict_bool(key: str, default: bool) -> bool:
        if key not in body or body[key] is None:
            return default
        val = body[key]
        if not isinstance(val, bool):
            raise HTTPException(status_code=400, detail=f"Field '{key}' must be a boolean.")
        return val

    guarded_flag = _strict_bool("x_guarded_mcp", True)
    prefix_raw = body.get("x_mcp_prefix", "auto")
    if prefix_raw is None:
        prefix_mode = "auto"
    elif isinstance(prefix_raw, str) and prefix_raw.strip().lower() in {"on", "off", "auto"}:
        prefix_mode = prefix_raw.strip().lower()
    else:
        raise HTTPException(status_code=400, detail="Field 'x_mcp_prefix' must be 'on', 'off', or 'auto'.")

    allow_local_attachments = _strict_bool("x_allow_local_attachments", False if guarded_flag else True)
    require_existing_tab = _strict_bool("x_require_existing_tab", guarded_flag)
    new_chat = _strict_bool("x_new_chat", False)

    expected_profile = ""
    if "x_expected_profile" in body and body["x_expected_profile"] is not None:
        if not isinstance(body["x_expected_profile"], str):
            raise HTTPException(status_code=400, detail="Field 'x_expected_profile' must be a string.")
        expected_profile = body["x_expected_profile"].strip()

    request_id = ""
    if "x_request_id" in body and body["x_request_id"] is not None:
        if not isinstance(body["x_request_id"], str):
            raise HTTPException(status_code=400, detail="Field 'x_request_id' must be a string.")
        request_id = body["x_request_id"].strip()[:128]
    if not request_id:
        request_id = "mcp_" + uuid.uuid4().hex[:12]

    preferred_mode = ""
    if "x_preferred_mode" in body and body["x_preferred_mode"] is not None:
        pm = body["x_preferred_mode"]
        if not isinstance(pm, str) or pm.strip().lower() not in {"chat", "task", "keep"}:
            raise HTTPException(status_code=400, detail="Field 'x_preferred_mode' must be 'chat', 'task', or 'keep'.")
        preferred_mode = pm.strip().lower()

    inline_images: List[Dict[str, str]] = []
    if "x_inline_images" in body and body["x_inline_images"] is not None:
        raw_imgs = body["x_inline_images"]
        if not isinstance(raw_imgs, list):
            raise HTTPException(status_code=400, detail="Field 'x_inline_images' must be a list.")
        max_inline_imgs = int(_srv_attr("_MAX_INLINE_IMAGES", _MAX_INLINE_IMAGES))
        max_img_cap = int(_srv_attr("_MAX_INLINE_IMAGE_BYTES", _MAX_INLINE_IMAGE_BYTES))
        max_vid_cap = int(_srv_attr("_MAX_INLINE_VIDEO_BYTES", _MAX_INLINE_VIDEO_BYTES))
        max_turn_cap = int(_srv_attr("_MAX_TURN_TOTAL_MEDIA_BYTES", _MAX_TURN_TOTAL_MEDIA_BYTES))
        if len(raw_imgs) > max_inline_imgs:
            raise HTTPException(status_code=400, detail=f"Field 'x_inline_images' accepts at most {max_inline_imgs} images.")
        total_decoded_bytes = 0
        for idx, item in enumerate(raw_imgs):
            if not isinstance(item, dict):
                raise HTTPException(status_code=400, detail=f"x_inline_images[{idx}] must be an object.")
            raw_mime = str(item.get("mimeType") or item.get("mime_type") or "").strip().lower()
            mime = _normalize_media_mime(raw_mime)
            if not mime or mime not in _ALLOWED_INLINE_MEDIA_MIMES:
                raise HTTPException(status_code=400, detail=f"x_inline_images[{idx}] has unsupported mimeType '{raw_mime}'.")
            b64_data = item.get("dataBase64") or item.get("data_base64")
            if not isinstance(b64_data, str) or not b64_data.strip():
                raise HTTPException(status_code=400, detail=f"x_inline_images[{idx}] missing dataBase64.")
            b64_clean = b64_data.strip()
            max_bytes = max_vid_cap if mime in _ALLOWED_INLINE_VIDEO_MIMES else max_img_cap
            est_bytes = _estimate_base64_decoded_bytes(b64_clean)
            if est_bytes <= 0 or est_bytes > max_bytes:
                raise HTTPException(status_code=400, detail=f"x_inline_images[{idx}] exceeds {max_bytes} byte limit or is empty.")
            if total_decoded_bytes + est_bytes > max_turn_cap:
                raise HTTPException(status_code=400, detail=f"x_inline_images total size exceeds {max_turn_cap} byte turn limit.")
            try:
                decoded = base64.b64decode(b64_clean, validate=True)
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"x_inline_images[{idx}] invalid base64: {exc}") from exc
            if not decoded or len(decoded) > max_bytes:
                raise HTTPException(status_code=400, detail=f"x_inline_images[{idx}] exceeds {max_bytes} byte limit or is empty.")
            total_decoded_bytes += len(decoded)
            if total_decoded_bytes > max_turn_cap:
                raise HTTPException(status_code=400, detail=f"x_inline_images total size exceeds {max_turn_cap} byte turn limit.")
            default_ext = "mp4" if mime == "video/mp4" else ("webm" if mime == "video/webm" else "png")
            default_prefix = "video" if mime in _ALLOWED_INLINE_VIDEO_MIMES else "image"
            raw_fname = str(item.get("filename") or f"{default_prefix}_{idx + 1}.{default_ext}").strip()
            safe_fname = Path(raw_fname).name[:120] or f"{default_prefix}_{idx + 1}.{default_ext}"
            inline_images.append({"mimeType": mime, "dataBase64": b64_clean, "filename": safe_fname})

    return {
        "guarded": guarded_flag, "mcp_prefix": prefix_mode, "allow_local_attachments": allow_local_attachments,
        "require_existing_tab": require_existing_tab, "new_chat": new_chat, "expected_profile": expected_profile,
        "request_id": request_id, "preferred_mode": preferred_mode, "inline_images": inline_images,
    }


def _parse_conversation_lifecycle_options(body: Dict[str, Any], headers: Optional[Any] = None) -> Dict[str, Any]:
    raw_prefix = raw_caller = raw_ephemeral = None
    if isinstance(body, dict):
        if "x_title_prefix" in body and body["x_title_prefix"] is not None:
            if not isinstance(body["x_title_prefix"], str):
                raise HTTPException(status_code=400, detail="Field 'x_title_prefix' must be a string.")
            raw_prefix = body["x_title_prefix"]
        if "x_caller" in body and body["x_caller"] is not None:
            if not isinstance(body["x_caller"], str):
                raise HTTPException(status_code=400, detail="Field 'x_caller' must be a string.")
            raw_caller = body["x_caller"]
        if "x_ephemeral" in body and body["x_ephemeral"] is not None:
            if not isinstance(body["x_ephemeral"], bool):
                raise HTTPException(status_code=400, detail="Field 'x_ephemeral' must be a boolean.")
            raw_ephemeral = body["x_ephemeral"]

    if headers is not None:
        def _hdr(name: str) -> Any:
            val = headers.get(name)
            if val is not None:
                return val
            if isinstance(headers, dict):
                low_name = name.lower()
                for hk, hv in headers.items():
                    if str(hk).lower() == low_name:
                        return hv
            return None

        if raw_prefix is None and _hdr("x-bridge-title-prefix"):
            raw_prefix = str(_hdr("x-bridge-title-prefix"))
        if raw_caller is None and _hdr("x-bridge-caller"):
            raw_caller = str(_hdr("x-bridge-caller"))
        if raw_ephemeral is None:
            hdr_eph = _hdr("x-bridge-ephemeral")
            if hdr_eph is not None and str(hdr_eph).strip() != "":
                low = str(hdr_eph).strip().lower()
                if low in {"1", "true", "yes"}:
                    raw_ephemeral = True
                elif low in {"0", "false", "no"}:
                    raw_ephemeral = False
                else:
                    raise HTTPException(status_code=400, detail="Header 'X-Bridge-Ephemeral' must be a boolean ('true' or 'false').")

    ephemeral = bool(raw_ephemeral) if raw_ephemeral is not None else False
    caller_clean = _sanitize_title_text(raw_caller or "", max_len=40)
    title_prefix = "" if ephemeral else _format_title_prefix(raw_prefix or "", caller_clean)
    return {"title_prefix": title_prefix, "caller": caller_clean, "ephemeral": ephemeral}
