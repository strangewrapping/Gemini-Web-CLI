"""Local FastAPI bridge server facade wiring modular bridge.srv components."""

from __future__ import annotations

import logging
import os
import secrets
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PROJECT_ROOT = Path(os.environ.get("GEMINI_BRIDGE_ROOT", Path(__file__).resolve().parent.parent)).resolve()
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if __name__ == "__main__":
    sys.modules.setdefault("bridge.server", sys.modules[__name__])

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from bridge.features.updater import APP_VERSION as BRIDGE_VERSION, MIN_EXTENSION_VERSION
from bridge.media_store import MediaStore
from bridge.srv.browser_vis import _control_linux_browser_visibility, _control_macos_browser_visibility, _find_macos_browser_pids
from bridge.srv.config_helpers import (
    _MAX_INLINE_IMAGE_BYTES,
    _MAX_INLINE_IMAGES,
    _MAX_INLINE_VIDEO_BYTES,
    _MAX_TURN_TOTAL_MEDIA_BYTES,
    _extract_conv_id,
    _format_title_prefix,
    _map_bridge_error_code,
    _parse_conversation_lifecycle_options,
    _parse_guarded_mcp_options,
    _sanitize_title_text,
    load_config,
    load_or_create_token,
    save_config,
)
from bridge.srv.formatters import (
    context_guard_footer as _context_guard_footer,
    format_status_markdown as _format_status_markdown,
    format_usage_markdown as _format_usage_markdown,
)
from bridge.srv.handoff import perform_handoff as _perform_handoff
from bridge.srv.lease import _has_active_leases as _has_active_leases_impl, _is_lease_pid_alive, _trigger_graceful_shutdown as _trigger_shutdown_impl, make_lifespan
from bridge.srv.routes_api import register_api_routes
from bridge.srv.routes_llm import register_llm_routes
from bridge.srv.routes_media import register_media_routes, upload_media_impl as _upload_media_impl
from bridge.srv.routes_session import register_session_routes
from bridge.srv.state import BridgeState, ExtensionConnection, SessionMetrics
from bridge.srv.stream_core import stream_turn_chunks as _stream_turn_chunks
from bridge.srv.turn_engine import execute_web_turn as _execute_web_turn
from bridge.srv.ws_extension import register_ws_routes

CONFIG_PATH = PROJECT_ROOT / "config.json"
SECRETS_PATH = PROJECT_ROOT / "secrets.json"
MEDIA_DIR = PROJECT_ROOT / "media"
HANDOFFS_DIR = PROJECT_ROOT / "handoffs"
LOGS_DIR = PROJECT_ROOT / "logs"
PROFILES_DIR = PROJECT_ROOT / "profiles"
USAGE_LEDGER_PATH = LOGS_DIR / "usage.jsonl"
LAST_SESSION_PATH = LOGS_DIR / "last_session.json"
PENDING_HANDOFF_PATH = LOGS_DIR / "pending_handoff.json"
STATIC_DIR = Path(__file__).resolve().parent / "static"

for _d in (LOGS_DIR, HANDOFFS_DIR, MEDIA_DIR, PROFILES_DIR):
    _d.mkdir(parents=True, exist_ok=True)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("gemini_bridge")

state = BridgeState(PROJECT_ROOT)
app = FastAPI(title="Gemini Web Local Bridge", version=BRIDGE_VERSION, lifespan=make_lifespan(state))


def _companion_origins() -> List[str]:
    port = int(state.config.get("port") or 18765)
    return [f"http://127.0.0.1:{port}", f"http://localhost:{port}"]


def _trusted_companion_origin(origin: str) -> bool:
    return origin in _companion_origins()


@app.middleware("http")
async def restrict_browser_control_origins(request: Request, call_next):
    origin = request.headers.get("origin")
    if request.url.path.startswith("/api/") and origin and not _trusted_companion_origin(origin):
        return JSONResponse({"detail": "Untrusted browser origin."}, status_code=403)
    return await call_next(request)


app.add_middleware(CORSMiddleware, allow_origins=_companion_origins(), allow_methods=["*"], allow_headers=["*"])
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


def verify_api_auth(request: Request) -> None:
    key = request.headers.get("x-goog-api-key") or ""
    if not key:
        auth = request.headers.get("authorization") or ""
        if auth.lower().startswith("bearer "):
            key = auth[7:].strip()
    if not key:
        key = request.query_params.get("key") or ""
    if not key or not secrets.compare_digest(key, state.token):
        raise HTTPException(status_code=401, detail="Invalid or missing local bridge API key.")


def open_local_path(path: Path) -> Tuple[bool, str]:
    """Cross-platform helper to open a local file with the OS default application."""
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True, ""
        if os.name == "nt" or hasattr(os, "startfile"):
            os.startfile(str(path))  # type: ignore[attr-defined]
            return True, ""
        if sys.platform.startswith("linux"):
            subprocess.Popen(["xdg-open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True, ""
        return False, f"Unsupported platform for opening local files: {sys.platform}"
    except Exception as exc:
        return False, str(exc)


# Backward-compatible top-level helpers bound to `state`
def _has_active_leases(lease_file: Path, *, now: Optional[float] = None) -> bool:
    return _has_active_leases_impl(state, lease_file, now=now)


def _trigger_graceful_shutdown() -> None:
    _trigger_shutdown_impl(state)


def format_status_markdown() -> str:
    return _format_status_markdown(state)


def format_usage_markdown(official_override: Optional[Dict[str, Any]] = None) -> str:
    return _format_usage_markdown(state, official_override)


def context_guard_footer() -> str:
    return _context_guard_footer(state)


def execute_web_turn(ext: ExtensionConnection, prompt_text: str, images: List[Dict[str, Any]], **kwargs: Any):
    return _execute_web_turn(state, ext, prompt_text, images, **kwargs)


def perform_handoff(ext: ExtensionConnection):
    return _perform_handoff(state, ext, execute_web_turn)


def stream_turn_chunks(body: Dict[str, Any], model_alias: str, **kwargs: Any):
    return _stream_turn_chunks(state, body, model_alias, **kwargs)


async def api_upload_media(file: UploadFile = File(...), inject: bool = Form(True)) -> JSONResponse:
    return await _upload_media_impl(state, file=file, inject=inject)


register_llm_routes(app, state, verify_api_auth)
register_ws_routes(app, state, STATIC_DIR, _trusted_companion_origin)
register_api_routes(app, state, verify_api_auth)
register_session_routes(app, state, verify_api_auth)
register_media_routes(app, state)


if __name__ == "__main__":
    import uvicorn

    cfg = load_config()
    host = str(cfg.get("host") or "127.0.0.1")
    port = int(cfg.get("port") or 18765)
    (LOGS_DIR / "bridge.pid").write_text(str(os.getpid()), encoding="utf-8")
    uvi_config = uvicorn.Config(app, host=host, port=port, log_level="warning", access_log=False)
    uvi_server = uvicorn.Server(uvi_config)
    state.uvicorn_server = uvi_server
    uvi_server.run()
