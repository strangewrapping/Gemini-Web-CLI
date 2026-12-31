"""File Staging & media upload/inject/open REST endpoints."""

from __future__ import annotations

import base64
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, List, Optional

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse

from bridge.constants import get_lsm_standalone_root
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

    _EXEC_EXTS = frozenset({
        ".exe", ".msi", ".bat", ".cmd", ".ps1", ".vbs", ".vbe", ".js",
        ".jse", ".wsf", ".wsh", ".scr", ".com", ".pif", ".hta", ".reg", ".jar", ".lnk",
    })
    _downloaded_paths: set[Path] = set()

    def _downloads_dir() -> Path:
        dl = Path.home() / "Downloads"
        dl.mkdir(parents=True, exist_ok=True)
        return dl

    def _safe_filename(name: str, fallback: str = "download") -> str:
        clean = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", (name or "").strip()).strip(". ")
        return (clean[:120] or fallback)

    def _unique_dest(folder: Path, filename: str) -> Path:
        clean = _safe_filename(filename)
        dest = folder / clean
        if not dest.exists():
            return dest
        stem, suffix = dest.stem, dest.suffix
        for idx in range(1, 200):
            cand = folder / f"{stem} ({idx}){suffix}"
            if not cand.exists():
                return cand
        return folder / f"{stem}_{os.getpid()}{suffix}"

    def _resolve_allowed_local_file(raw_path: str) -> Optional[Path]:
        if not raw_path:
            return None
        try:
            target = Path(raw_path).expanduser().resolve()
        except Exception:
            return None
        if not target.is_file():
            return None
        if target in _downloaded_paths:
            return target
        roots = [state.media_store.media_dir.resolve(), _downloads_dir().resolve(), Path.cwd().resolve()]
        lsm_root = get_lsm_standalone_root() or Path(r"D:\LSM-Standalone")
        lsm_sess = lsm_root / "runtime" / "session.json"
        if lsm_sess.is_file():
            try:
                import json as _json
                ws_root = _json.loads(lsm_sess.read_text(encoding="utf-8")).get("workspace_root")
                if ws_root:
                    roots.append(Path(str(ws_root)).expanduser().resolve())
            except Exception:
                pass
        if any(target == r or r in target.parents for r in roots):
            return target
        return None

    @app.post("/api/media/save-to-downloads")
    async def api_save_to_downloads(request: Request) -> JSONResponse:
        body = await request.json()
        raw_path = str(body.get("path") or "").strip()
        target = _resolve_allowed_local_file(raw_path)
        if not target:
            raise HTTPException(status_code=404, detail="Source media file not found or outside allowed directories.")
        dl_dir = _downloads_dir()
        desired_name = _safe_filename(str(body.get("filename") or target.name), target.name)
        if Path(desired_name).suffix == "" and target.suffix:
            desired_name += target.suffix
        dest = _unique_dest(dl_dir, desired_name)
        try:
            shutil.copy2(target, dest)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)
        return JSONResponse({"ok": True, "saved_path": str(dest), "size_bytes": dest.stat().st_size})

    @app.post("/api/media/open-path")
    async def api_open_media_path(request: Request) -> JSONResponse:
        body = await request.json()
        target = _resolve_allowed_local_file(str(body.get("path") or "").strip())
        if not target:
            raise HTTPException(status_code=404, detail="File not found or outside allowed directories.")
        if target.suffix.lower() in _EXEC_EXTS:
            if os.name == "nt":
                try:
                    subprocess.Popen(["explorer.exe", "/select,", str(target)])
                    return JSONResponse({"ok": True, "revealed": True, "path": str(target)})
                except Exception as exc:
                    return JSONResponse({"ok": False, "error": str(exc)})
            ok, err = _open_local(target.parent)
            return JSONResponse({"ok": ok, "revealed": True, "error": err})
        ok, err = _open_local(target)
        return JSONResponse({"ok": True, "path": str(target)} if ok else {"ok": False, "error": err or "Failed to open file"})

    @app.post("/api/media/download-remote")
    async def api_download_remote_file(request: Request) -> JSONResponse:
        body = await request.json()
        url = str(body.get("url") or "").strip()
        filename = _safe_filename(str(body.get("filename") or "attachment"), "attachment")
        source_type = str(body.get("source_type") or "url").strip().lower()
        if not url or not re.match(r"^(?:https?://|blob:|data:)", url, re.IGNORECASE):
            raise HTTPException(status_code=400, detail="Missing or unsupported bound download URL.")
        ext = state.get_active_extension()
        if not ext:
            raise HTTPException(status_code=503, detail="Extension not connected.")
        try:
            resp = await state.send_ext_request(
                ext,
                {"type": "DOWNLOAD_FILE", "url": url, "filename": filename, "sourceType": source_type},
                timeout_s=125.0,
            )
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=502)

        if not resp or not resp.get("ok"):
            return JSONResponse({"ok": False, "error": str((resp or {}).get("error") or "Browser download failed.")})

        local_path = str(resp.get("localPath") or "").strip()
        if local_path:
            p = Path(local_path)
            try:
                _downloaded_paths.add(p.resolve())
            except Exception:
                pass
            sz = int(resp.get("sizeBytes") or (p.stat().st_size if p.is_file() else 0))
            return JSONResponse({"ok": True, "local_path": local_path, "size_bytes": sz, "filename": p.name})

        b64 = str(resp.get("dataBase64") or "")
        if b64:
            try:
                raw = base64.b64decode(b64)
            except Exception as exc:
                return JSONResponse({"ok": False, "error": f"Invalid base64 payload: {exc}"})
            dest = _unique_dest(_downloads_dir(), filename)
            dest.write_bytes(raw)
            return JSONResponse({"ok": True, "local_path": str(dest), "size_bytes": len(raw), "filename": dest.name})

        return JSONResponse({"ok": False, "error": "Extension returned neither localPath nor file payload."})
