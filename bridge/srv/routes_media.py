"""File Staging & media upload/inject/open REST endpoints."""

from __future__ import annotations

import base64
import sys
from pathlib import Path
from typing import Any, List

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse

from bridge.media_store import (
    ALLOWED_VIDEO_MIMES as _ALLOWED_VIDEO_MIMES,
    MAX_INLINE_IMAGE_BYTES as _MAX_IMAGE_BYTES,
    MAX_LOCAL_VIDEO_BYTES as _MAX_VIDEO_BYTES,
    normalize_media_mime as _normalize_media_mime,
)


async def upload_media_impl(state: Any, *, file: UploadFile, inject: bool = True) -> JSONResponse:
    mime = _normalize_media_mime(file.content_type, file.filename or "")
    if not mime:
        raise HTTPException(
            status_code=400,
            detail="Unsupported file type. Allowed: Images (PNG/JPG/WebP/GIF), Documents (PDF/DOCX/XLSX/PPTX/CSV/TXT/MD/JSON/Code), Video (MP4/WebM).",
        )
    srv = sys.modules.get("bridge.server")
    max_img = int(getattr(srv, "_MAX_INLINE_IMAGE_BYTES", _MAX_IMAGE_BYTES)) if srv else _MAX_IMAGE_BYTES
    max_vid = int(getattr(srv, "_MAX_INLINE_VIDEO_BYTES", _MAX_VIDEO_BYTES)) if srv else _MAX_VIDEO_BYTES
    is_image = mime.startswith("image/")
    is_video = mime in _ALLOWED_VIDEO_MIMES
    max_bytes = max_img if is_image else max_vid
    chunks: List[bytes] = []
    total_read = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total_read += len(chunk)
        if total_read > max_bytes:
            kind = "Image" if is_image else ("Video" if is_video else "Document")
            raise HTTPException(status_code=400, detail=f"{kind} exceeds {max_bytes} byte limit.")
        chunks.append(chunk)
    raw = b"".join(chunks)
    if not raw:
        raise HTTPException(status_code=400, detail="Empty upload.")
    rec = state.media_store.save_bytes(raw, mime_type=mime, source="upload", alt=file.filename or "upload")
    await state.broadcast_companion({"type": "MEDIA_ADDED", "item": rec})

    injected, inject_error = False, ""
    if inject:
        ext = state.get_active_extension()
        if ext:
            try:
                resp = await state.send_ext_request(
                    ext,
                    {"type": "UPLOAD_ONLY", "images": [{"mimeType": mime, "dataBase64": base64.b64encode(raw).decode("ascii"), "filename": rec["filename"]}]},
                    timeout_s=105.0 if is_video else 35.0,
                )
                injected, inject_error = bool(resp.get("ok")), str(resp.get("error") or "")
            except Exception as exc:
                inject_error = str(exc)
        else:
            inject_error = "Extension not connected."

    path_str = rec["path"]
    tag = "@img" if is_image else ("@video" if is_video else "@attach")
    directive = f'{tag}:"{path_str}"' if " " in path_str else f"{tag}:{path_str}"
    return JSONResponse({"ok": True, "item": rec, "injected": injected, "inject_error": inject_error, "img_directive": directive})


def register_media_routes(app: FastAPI, state: Any) -> None:
    def _open_local(path: Path):
        srv = sys.modules.get("bridge.server")
        fn = getattr(srv, "open_local_path", None) if srv is not None else None
        if callable(fn):
            return fn(path)
        import os
        if hasattr(os, "startfile"):
            os.startfile(str(path))  # type: ignore[attr-defined]
            return True, ""
        return False, "open_local_path unavailable"

    def _media_dir() -> Path:
        srv = sys.modules.get("bridge.server")
        return Path(getattr(srv, "MEDIA_DIR", state._default_root / "media"))

    @app.get("/api/media")
    async def api_list_media() -> JSONResponse:
        return JSONResponse({"items": state.media_store.list_media()})

    @app.post("/api/media/upload")
    async def api_upload_media(file: UploadFile = File(...), inject: bool = Form(True)) -> JSONResponse:
        return await upload_media_impl(state, file=file, inject=inject)

    @app.post("/api/media/inject")
    async def api_inject_staged_media(request: Request) -> JSONResponse:
        body = await request.json()
        target = state.media_store.resolve_safe_path(str(body.get("filename") or ""))
        if not target:
            raise HTTPException(status_code=404, detail="Staged file not found.")
        ext = state.get_active_extension()
        if not ext:
            raise HTTPException(status_code=503, detail="Extension not connected.")
        mime = _normalize_media_mime("", target.name) or "application/octet-stream"
        raw = target.read_bytes()
        resp = await state.send_ext_request(
            ext,
            {"type": "UPLOAD_ONLY", "images": [{"mimeType": mime, "dataBase64": base64.b64encode(raw).decode("ascii"), "filename": target.name}]},
            timeout_s=105.0 if mime in _ALLOWED_VIDEO_MIMES else 35.0,
        )
        return JSONResponse({"ok": bool(resp.get("ok")), "error": str(resp.get("error") or "")})

    @app.delete("/api/media/{filename}")
    async def api_delete_staged_media(filename: str) -> JSONResponse:
        ok = state.media_store.delete_item(filename)
        if ok:
            await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
        return JSONResponse({"ok": ok})

    @app.post("/api/media/clear")
    async def api_clear_staged_media() -> JSONResponse:
        removed = state.media_store.clear_all()
        await state.broadcast_companion({"type": "STATE", "state": state.snapshot()})
        return JSONResponse({"ok": True, "removed": removed})

    @app.post("/api/media/open")
    async def api_open_media(request: Request) -> JSONResponse:
        body = await request.json()
        target = state.media_store.resolve_safe_path(str(body.get("filename") or ""))
        if not target:
            raise HTTPException(status_code=404, detail="Media file not found.")
        ok, err = _open_local(target)
        return JSONResponse({"ok": True} if ok else {"ok": False, "error": err or "Failed to open media file"})

    @app.post("/api/media/open-folder")
    async def api_open_media_folder() -> JSONResponse:
        mdir = _media_dir()
        mdir.mkdir(parents=True, exist_ok=True)
        ok, err = _open_local(mdir)
        return JSONResponse({"ok": True, "path": str(mdir)} if ok else {"ok": False, "error": err or "Failed to open media folder"})
