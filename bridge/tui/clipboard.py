"""Win32 clipboard helpers and Claude Code-style paste chip management."""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import struct
import subprocess
import tempfile
import time
import uuid
import zlib
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.document import Document

from bridge.media_store import EXT_TO_MIME, MAX_TURN_MEDIA_COUNT, SUPPORTED_IMAGE_EXTS

CF_BITMAP = 2
CF_DIB = 8
CF_UNICODETEXT = 13
CF_HDROP = 15
CF_DIBV5 = 17
GMEM_MOVEABLE = 0x0002

SUPPORTED_PASTE_IMAGE_EXTS = SUPPORTED_IMAGE_EXTS
SUPPORTED_PASTE_FILE_EXTS = set(EXT_TO_MIME.keys())
EXT_TO_IMAGE_MIME = dict(EXT_TO_MIME)


def clipboard_set(text: str) -> bool:
    """Copy Unicode text to Windows clipboard via 64-bit-safe Win32 API (zero console flash)."""
    if not text:
        return False
    if os.name == "nt":
        try:
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            user32.OpenClipboard.argtypes = [ctypes.c_void_p]
            user32.OpenClipboard.restype = ctypes.c_int
            user32.EmptyClipboard.argtypes = []
            user32.EmptyClipboard.restype = ctypes.c_int
            user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
            user32.SetClipboardData.restype = ctypes.c_void_p
            user32.CloseClipboard.argtypes = []
            user32.CloseClipboard.restype = ctypes.c_int
            kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
            kernel32.GlobalAlloc.restype = ctypes.c_void_p
            kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
            kernel32.GlobalLock.restype = ctypes.c_void_p
            kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
            kernel32.GlobalUnlock.restype = ctypes.c_int
            kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
            kernel32.GlobalFree.restype = ctypes.c_void_p

            raw = (text.replace("\r\n", "\n").replace("\n", "\r\n") + "\x00").encode("utf-16-le")
            for _ in range(5):
                if user32.OpenClipboard(None):
                    break
                time.sleep(0.02)
            else:
                return False
            try:
                user32.EmptyClipboard()
                h_mem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(raw))
                if not h_mem:
                    return False
                ptr = kernel32.GlobalLock(h_mem)
                if not ptr:
                    kernel32.GlobalFree(h_mem)
                    return False
                ctypes.memmove(ptr, raw, len(raw))
                kernel32.GlobalUnlock(h_mem)
                if not user32.SetClipboardData(CF_UNICODETEXT, h_mem):
                    kernel32.GlobalFree(h_mem)
                    return False
                return True
            finally:
                user32.CloseClipboard()
        except Exception:
            pass
    try:
        subprocess.run(["clip.exe"], input=text.encode("utf-8"), check=True)
        return True
    except Exception:
        return False


def clipboard_get() -> str:
    """Read Unicode text from Windows clipboard via 64-bit-safe Win32 API."""
    if os.name == "nt":
        try:
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            user32.OpenClipboard.argtypes = [ctypes.c_void_p]
            user32.OpenClipboard.restype = ctypes.c_int
            user32.GetClipboardData.argtypes = [ctypes.c_uint]
            user32.GetClipboardData.restype = ctypes.c_void_p
            user32.CloseClipboard.argtypes = []
            user32.CloseClipboard.restype = ctypes.c_int
            kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
            kernel32.GlobalLock.restype = ctypes.c_void_p
            kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
            kernel32.GlobalUnlock.restype = ctypes.c_int

            if not user32.OpenClipboard(None):
                return ""
            try:
                handle = user32.GetClipboardData(CF_UNICODETEXT)
                if not handle:
                    return ""
                ptr = kernel32.GlobalLock(handle)
                if not ptr:
                    return ""
                try:
                    return ctypes.wstring_at(ptr).replace("\r\n", "\n").replace("\r", "\n")
                finally:
                    kernel32.GlobalUnlock(handle)
            finally:
                user32.CloseClipboard()
        except Exception:
            return ""
    return ""


def _png_chunk(tag: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)


def dib_to_png(dib: bytes) -> Optional[bytes]:
    """Convert uncompressed 24-bit/32-bit Windows CF_DIB/CF_DIBV5 bytes into PNG."""
    if not dib or len(dib) < 40:
        return None
    bi_size, width, height, _planes, bpp, compression = struct.unpack_from("<IiiHHI", dib, 0)
    if width <= 0 or height == 0 or width > 16384 or abs(height) > 16384:
        return None
    if bpp not in (24, 32) or compression not in (0, 3):
        return None

    abs_h = abs(height)
    top_down = height < 0
    clr_used = struct.unpack_from("<I", dib, 32)[0] if bi_size >= 40 else 0
    extra_masks = 12 if (bi_size == 40 and compression == 3) else 0
    px_offset = bi_size + extra_masks + clr_used * 4

    stride = width * 4 if bpp == 32 else ((width * 3 + 3) // 4) * 4
    if px_offset + stride * abs_h > len(dib):
        return None

    rows: List[bytes] = []
    y_iter = range(abs_h) if top_down else range(abs_h - 1, -1, -1)
    if bpp == 32:
        for y in y_iter:
            start = px_offset + y * stride
            src = dib[start : start + width * 4]
            row = bytearray(1 + width * 3)
            row[1::3] = src[2::4]
            row[2::3] = src[1::4]
            row[3::3] = src[0::4]
            rows.append(bytes(row))
    else:
        row_bytes_len = width * 3
        for y in y_iter:
            start = px_offset + y * stride
            src = dib[start : start + row_bytes_len]
            row = bytearray(1 + row_bytes_len)
            row[1::3] = src[2::3]
            row[2::3] = src[1::3]
            row[3::3] = src[0::3]
            rows.append(bytes(row))

    ihdr = struct.pack(">IIBBBBB", width, abs_h, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"".join(rows), level=6)
    return b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b"")


def _png_dims_label(raw_bytes: bytes) -> str:
    if len(raw_bytes) >= 24 and raw_bytes.startswith(b"\x89PNG\r\n\x1a\n") and raw_bytes[12:16] == b"IHDR":
        w, h = struct.unpack_from(">II", raw_bytes, 16)
        if 0 < w <= 32768 and 0 < h <= 32768:
            return f"{w}×{h} · "
    return ""


def clipboard_get_image_items() -> List[Tuple[bytes, str, str]]:
    """Read copied image(s) or multi-selected file(s) from the Windows clipboard."""
    if os.name != "nt":
        return []
    stamp = time.strftime("%Y%m%d_%H%M%S")
    rand = uuid.uuid4().hex[:6]
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        shell32 = ctypes.windll.shell32

        user32.OpenClipboard.argtypes = [ctypes.c_void_p]
        user32.OpenClipboard.restype = ctypes.c_int
        user32.CloseClipboard.argtypes = []
        user32.CloseClipboard.restype = ctypes.c_int
        user32.IsClipboardFormatAvailable.argtypes = [ctypes.c_uint]
        user32.IsClipboardFormatAvailable.restype = ctypes.c_int
        user32.RegisterClipboardFormatW.argtypes = [ctypes.c_wchar_p]
        user32.RegisterClipboardFormatW.restype = ctypes.c_uint
        user32.GetClipboardData.argtypes = [ctypes.c_uint]
        user32.GetClipboardData.restype = ctypes.c_void_p
        kernel32.GlobalSize.argtypes = [ctypes.c_void_p]
        kernel32.GlobalSize.restype = ctypes.c_size_t
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalUnlock.restype = ctypes.c_int
        shell32.DragQueryFileW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_uint]
        shell32.DragQueryFileW.restype = ctypes.c_uint

        cf_png = user32.RegisterClipboardFormatW("PNG")
        has_hdrop = bool(user32.IsClipboardFormatAvailable(CF_HDROP))
        has_png = bool(cf_png and user32.IsClipboardFormatAvailable(cf_png))
        has_dibv5 = bool(user32.IsClipboardFormatAvailable(CF_DIBV5))
        has_dib = bool(user32.IsClipboardFormatAvailable(CF_DIB))
        has_bmp = bool(user32.IsClipboardFormatAvailable(CF_BITMAP))

        if not (has_hdrop or has_png or has_dibv5 or has_dib or has_bmp):
            return []
        for _ in range(6):
            if user32.OpenClipboard(None):
                break
            time.sleep(0.025)
        else:
            return []
        try:
            if has_hdrop:
                hdrop = user32.GetClipboardData(CF_HDROP)
                count = int(shell32.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0)) if hdrop else 0
                if count >= 1:
                    found: List[Tuple[bytes, str, str]] = []
                    buf = ctypes.create_unicode_buffer(1024)
                    for idx in range(min(count, MAX_TURN_MEDIA_COUNT)):
                        if shell32.DragQueryFileW(hdrop, idx, buf, 1024):
                            p = Path(buf.value)
                            ext = p.suffix.lower()
                            if p.is_file() and ext in SUPPORTED_PASTE_FILE_EXTS:
                                try:
                                    found.append((p.read_bytes(), ext, p.name))
                                except Exception:
                                    pass
                    if found:
                        return found

            if has_png:
                h = user32.GetClipboardData(cf_png)
                if h:
                    sz = kernel32.GlobalSize(h)
                    ptr = kernel32.GlobalLock(h)
                    if ptr and sz > 8:
                        try:
                            raw = ctypes.string_at(ptr, sz)
                            if raw.startswith(b"\x89PNG\r\n\x1a\n"):
                                iend = raw.find(b"\x00\x00\x00\x00IEND\xaeB`\x82")
                                if iend != -1:
                                    raw = raw[: iend + 12]
                                return [(raw, ".png", f"clip_{stamp}_{rand}.png")]
                        finally:
                            kernel32.GlobalUnlock(h)

            for fmt in ((CF_DIBV5, CF_DIB) if has_dibv5 else (CF_DIB,)):
                if not user32.IsClipboardFormatAvailable(fmt):
                    continue
                h = user32.GetClipboardData(fmt)
                if not h:
                    continue
                sz = kernel32.GlobalSize(h)
                ptr = kernel32.GlobalLock(h)
                if ptr and sz >= 40:
                    try:
                        dib = ctypes.string_at(ptr, sz)
                    finally:
                        kernel32.GlobalUnlock(h)
                    png_bytes = dib_to_png(dib)
                    if png_bytes:
                        return [(png_bytes, ".png", f"clip_{stamp}_{rand}.png")]
        finally:
            user32.CloseClipboard()

        if has_bmp:
            tmp_png = Path(tempfile.gettempdir()) / f"gwb_clip_{stamp}_{rand}.png"
            try:
                ps_cmd = (
                    "Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
                    "$img = [System.Windows.Forms.Clipboard]::GetImage(); "
                    f"if ($img) {{ $img.Save('{str(tmp_png)}', [System.Drawing.Imaging.ImageFormat]::Png); $img.Dispose() }}"
                )
                subprocess.run(
                    ["powershell", "-NoProfile", "-STA", "-Command", ps_cmd],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if tmp_png.is_file() and tmp_png.stat().st_size > 0:
                    return [(tmp_png.read_bytes(), ".png", f"clip_{stamp}_{rand}.png")]
            finally:
                try:
                    tmp_png.unlink(missing_ok=True)
                except Exception:
                    pass
    except Exception:
        return []
    return []


def clipboard_get_image_bytes() -> Optional[Tuple[bytes, str, str]]:
    """Read the first image or copied file from the Windows clipboard."""
    items = clipboard_get_image_items()
    return items[0] if items else None


_DEFAULT_CLIPBOARD_GET_IMAGE_BYTES = clipboard_get_image_bytes


_CHIP_TOKEN_RE = re.compile(r"\[(?:Image|PDF|Video|File|Pasted text) #(\d+)(?::[^\]]*| [^\]]*)?\]")
_MAX_PERSISTED_CHIPS = 120


class PasteManager:
    """Stages pasted images/files/long text as persistent chips and expands them on submit."""

    def __init__(
        self,
        *,
        client: httpx.Client,
        base_url: str,
        project_root: Path,
        show_toast: Callable[[str, float], None],
        invalidate: Callable[[], None],
        registry_path: Optional[Path] = None,
    ) -> None:
        self._client = client
        self._base_url = base_url
        self._project_root = project_root
        self._show_toast = show_toast
        self._invalidate = invalidate
        self._registry_path: Optional[Path] = (
            registry_path
            if registry_path is not None
            else (None if os.environ.get("PYTEST_CURRENT_TEST") else (project_root / "logs" / ".paste_registry.json"))
        )
        self.counter = 0
        self.registry: Dict[str, Dict[str, str]] = {}
        self.last_collapsed: Dict[str, Any] = {"chip": "", "text": "", "ts": 0.0}
        self._last_dup_warn: Dict[str, Any] = {"sha256": "", "ts": 0.0}
        self.last_paste_ts: float = 0.0
        self._load_registry()

    def _load_registry(self) -> None:
        if self._registry_path is None or not self._registry_path.is_file():
            return
        try:
            raw = json.loads(self._registry_path.read_text(encoding="utf-8"))
        except Exception:
            return
        if not isinstance(raw, dict):
            return
        items = raw.get("registry") if isinstance(raw.get("registry"), dict) else {}
        max_num = int(raw.get("counter") or 0)
        for chip, meta in items.items():
            if not isinstance(chip, str) or not isinstance(meta, dict):
                continue
            kind = str(meta.get("kind") or "")
            if kind in {"image", "video", "file"}:
                p_str = str(meta.get("path") or "")
                if not p_str or not Path(p_str).is_file():
                    continue
                entry: Dict[str, str] = {"kind": kind, "path": p_str}
                if meta.get("sha256"):
                    entry["sha256"] = str(meta["sha256"])
                self.registry[chip] = entry
            elif kind == "text":
                txt = str(meta.get("text") or "")
                if not txt:
                    continue
                self.registry[chip] = {"kind": "text", "text": txt}
            m = _CHIP_TOKEN_RE.fullmatch(chip)
            if m:
                max_num = max(max_num, int(m.group(1)))
        self.counter = max(self.counter, max_num)

    def _save_registry(self) -> None:
        if self._registry_path is None:
            return
        try:
            if len(self.registry) > _MAX_PERSISTED_CHIPS:
                keep_keys = list(self.registry.keys())[-_MAX_PERSISTED_CHIPS:]
                self.registry = {k: self.registry[k] for k in keep_keys}
            self._registry_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {"counter": self.counter, "registry": self.registry}
            self._registry_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    def count_file_chips_in_text(self, text: str) -> int:
        if not text or "[" not in text:
            return 0
        total = 0
        for m in _CHIP_TOKEN_RE.finditer(text):
            chip = m.group(0)
            meta = self.registry.get(chip)
            if meta and meta.get("kind") in {"image", "video", "file"}:
                total += 1
        return total

    def inspect_chips_in_text(self, text: str) -> Tuple[int, int]:
        """Return (valid_bound_chips, missing_or_unbound_chips) found in composer text."""
        if not text or "[" not in text:
            return 0, 0
        valid = 0
        missing = 0
        for m in _CHIP_TOKEN_RE.finditer(text):
            chip = m.group(0)
            meta = self.registry.get(chip)
            if not meta:
                missing += 1
            elif meta.get("kind") in {"image", "video", "file"}:
                p_str = str(meta.get("path") or "")
                if p_str and Path(p_str).is_file():
                    valid += 1
                else:
                    missing += 1
            elif meta.get("kind") == "text" and meta.get("text"):
                valid += 1
            else:
                missing += 1
        return valid, missing

    def reset_last_collapsed(self) -> None:
        self.last_collapsed.update({"chip": "", "text": "", "ts": 0.0})

    def find_duplicate_chip_in_text(self, text: str, sha256: str) -> Optional[str]:
        if not text or not sha256 or "[" not in text:
            return None
        for m in _CHIP_TOKEN_RE.finditer(text):
            chip = m.group(0)
            meta = self.registry.get(chip)
            if not meta or meta.get("kind") not in {"image", "video", "file"}:
                continue
            existing_hash = meta.get("sha256")
            if not existing_hash:
                p_str = str(meta.get("path") or "")
                if p_str and Path(p_str).is_file():
                    try:
                        existing_hash = hashlib.sha256(Path(p_str).read_bytes()).hexdigest()
                        meta["sha256"] = existing_hash
                    except Exception:
                        existing_hash = ""
            if existing_hash and existing_hash == sha256:
                return chip
        return None

    def register_file_chip(self, path: Path, display_name: str = "", *, sha256: str = "") -> str:
        self.counter += 1
        ext = path.suffix.lower()
        name = display_name or path.name
        short_name = name if len(name) <= 28 else (name[:22] + "…" + ext)
        if ext in SUPPORTED_PASTE_IMAGE_EXTS:
            chip, kind = f"[Image #{self.counter}]", "image"
        elif ext == ".pdf":
            chip, kind = f"[PDF #{self.counter}: {short_name}]", "file"
        elif ext in {".mp4", ".webm"}:
            chip, kind = f"[Video #{self.counter}: {short_name}]", "video"
        else:
            chip, kind = f"[File #{self.counter}: {short_name}]", "file"
        digest = sha256
        if not digest and path.is_file():
            try:
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
            except Exception:
                digest = ""
        entry: Dict[str, str] = {"kind": kind, "path": str(path)}
        if digest:
            entry["sha256"] = digest
        self.registry[chip] = entry
        self._save_registry()
        return chip

    def stage_and_register_file(self, raw_bytes: bytes, ext: str, filename: str, *, sha256: str = "") -> Optional[str]:
        digest = sha256 or hashlib.sha256(raw_bytes).hexdigest()
        mime = EXT_TO_IMAGE_MIME.get(ext.lower(), "application/octet-stream")
        saved_path: Optional[Path] = None
        try:
            r = self._client.post(
                f"{self._base_url}/api/media/upload",
                files={"file": (filename, raw_bytes, mime)},
                data={"inject": "false"},
                timeout=8.0,
            )
            if r.status_code == 200:
                item = (r.json() or {}).get("item") or {}
                if item.get("path"):
                    saved_path = Path(str(item["path"]))
        except Exception:
            pass
        if saved_path is None or not saved_path.exists():
            try:
                media_dir = self._project_root / "media"
                media_dir.mkdir(parents=True, exist_ok=True)
                saved_path = media_dir / filename
                saved_path.write_bytes(raw_bytes)
            except Exception:
                return None
        return self.register_file_chip(saved_path, display_name=filename, sha256=digest)

    @staticmethod
    def _detect_single_local_file(raw: str) -> Optional[Path]:
        s = (raw or "").strip()
        if not s or "\n" in s or len(s) > 360:
            return None
        if len(s) >= 2 and s[0] == s[-1] and s[0] in {'"', "'"}:
            s = s[1:-1].strip()
        if not s:
            return None
        try:
            p = Path(s)
            if p.suffix.lower() in SUPPORTED_PASTE_FILE_EXTS and p.is_file():
                return p.resolve()
        except Exception:
            return None
        return None

    def handle_text_paste(self, buf: Optional[Buffer], raw_text: str) -> None:
        if buf is None or not raw_text:
            return
        self.last_paste_ts = time.monotonic()
        norm = raw_text.replace("\r\n", "\n").replace("\r", "\n")

        local_file = self._detect_single_local_file(norm)
        if local_file is not None:
            if self.count_file_chips_in_text(buf.text) >= MAX_TURN_MEDIA_COUNT:
                self._show_toast(f"⚠ 单轮最多 {MAX_TURN_MEDIA_COUNT} 个附件（当前输入框已满）", 3.2)
                self._invalidate()
                return
            try:
                chip = self.stage_and_register_file(local_file.read_bytes(), local_file.suffix.lower(), local_file.name)
            except Exception:
                chip = self.register_file_chip(local_file)
            if chip:
                sep = " " if (buf.text and not buf.text.endswith((" ", "\n"))) else ""
                buf.insert_text(f"{sep}{chip} ")
                self._show_toast(f"✓ 已暂存并附加 {chip}", 2.6)
                self._invalidate()
                return

        now_ts = time.monotonic()
        if (
            self.last_collapsed["chip"]
            and self.last_collapsed["text"] == norm
            and (now_ts - float(self.last_collapsed["ts"])) <= 8.0
            and self.last_collapsed["chip"] in buf.text
        ):
            old_chip = self.last_collapsed["chip"]
            new_full = buf.text.replace(old_chip, norm, 1)
            buf.document = Document(new_full, cursor_position=len(new_full))
            self.reset_last_collapsed()
            self._show_toast("✓ 已展开粘贴原文本", 2.6)
            self._invalidate()
            return

        lines = norm.split("\n")
        if len(lines) >= 4 or len(norm) >= 300:
            self.counter += 1
            chip = (
                f"[Pasted text #{self.counter} +{len(lines) - 1} lines]"
                if len(lines) > 1
                else f"[Pasted text #{self.counter} {len(norm)} chars]"
            )
            self.registry[chip] = {"kind": "text", "text": norm}
            self._save_registry()
            self.last_collapsed.update({"chip": chip, "text": norm, "ts": now_ts})
            sep = " " if (buf.text and not buf.text.endswith((" ", "\n"))) else ""
            buf.insert_text(f"{sep}{chip} ")
            self._show_toast(f"已折叠粘贴 {chip} · 再次粘贴可展开", 3.2)
            self._invalidate()
            return

        buf.insert_text(norm)
        self._invalidate()

    def expand_chips(self, raw: str) -> str:
        if not self.registry or "[" not in raw:
            return raw
        out = raw
        for chip in sorted(self.registry.keys(), key=len, reverse=True):
            if chip not in out:
                continue
            meta = self.registry[chip]
            k = meta.get("kind")
            if k in {"image", "video", "file"}:
                p = meta.get("path") or ""
                tag = "@img" if k == "image" else ("@video" if k == "video" else "@attach")
                repl = f' {tag}:"{p}" '
            else:
                repl = meta.get("text") or ""
            out = out.replace(chip, repl)
        return out

    def paste_into_composer(self, buf: Optional[Buffer]) -> None:
        if buf is None:
            return
        self.last_paste_ts = time.monotonic()
        if clipboard_get_image_bytes is not _DEFAULT_CLIPBOARD_GET_IMAGE_BYTES:
            single = clipboard_get_image_bytes()
            items = [single] if single is not None else []
        else:
            items = clipboard_get_image_items()
        if items:
            cur_cnt = self.count_file_chips_in_text(buf.text)
            if cur_cnt >= MAX_TURN_MEDIA_COUNT:
                self._show_toast(f"⚠ 单轮最多 {MAX_TURN_MEDIA_COUNT} 个附件（当前输入框已满）", 3.2)
                self._invalidate()
                return
            if len(items) == 1:
                raw_bytes, ext, fname = items[0]
                digest = hashlib.sha256(raw_bytes).hexdigest()
                dup_chip = self.find_duplicate_chip_in_text(buf.text, digest)
                now_ts = time.monotonic()
                if dup_chip and not (
                    self._last_dup_warn.get("sha256") == digest
                    and (now_ts - float(self._last_dup_warn.get("ts") or 0.0)) <= 4.5
                ):
                    self._last_dup_warn = {"sha256": digest, "ts": now_ts}
                    self._show_toast(
                        f"⚠ 剪贴板图片与 {dup_chip} 完全相同（可能未成功复制新图；再按 Ctrl+V 可强制重复）",
                        4.2,
                    )
                    self._invalidate()
                    return
                self._last_dup_warn = {"sha256": "", "ts": 0.0}
                chip = self.stage_and_register_file(raw_bytes, ext, fname, sha256=digest)
                if chip:
                    sep = " " if (buf.text and not buf.text.endswith((" ", "\n"))) else ""
                    buf.insert_text(f"{sep}{chip} ")
                    kb = max(1, len(raw_bytes) // 1024)
                    dims = _png_dims_label(raw_bytes)
                    self._show_toast(f"✓ 已暂存并附加 {chip} ({dims}{kb} KB)", 2.8)
                    self._invalidate()
                    return
            else:
                added_chips: List[str] = []
                skipped_dup = 0
                remaining = MAX_TURN_MEDIA_COUNT - cur_cnt
                for raw_bytes, ext, fname in items[:remaining]:
                    digest = hashlib.sha256(raw_bytes).hexdigest()
                    if self.find_duplicate_chip_in_text(buf.text, digest):
                        skipped_dup += 1
                        continue
                    chip = self.stage_and_register_file(raw_bytes, ext, fname, sha256=digest)
                    if chip:
                        sep = " " if (buf.text and not buf.text.endswith((" ", "\n"))) else ""
                        buf.insert_text(f"{sep}{chip} ")
                        added_chips.append(chip)
                if added_chips:
                    extra = f"（已跳过 {skipped_dup} 个重复）" if skipped_dup else ""
                    self._show_toast(f"✓ 已批量附加 {len(added_chips)} 个文件{extra}", 3.0)
                    self._invalidate()
                    return
                if skipped_dup:
                    self._show_toast(f"⚠ 选中的 {skipped_dup} 个文件均已在输入框中，已跳过重复", 3.2)
                    self._invalidate()
                    return
        pasted = clipboard_get()
        if pasted:
            self.handle_text_paste(buf, pasted)
        else:
            self._show_toast("剪贴板为空（支持文本、截图、PDF/文档）", 2.6)

    def try_backspace_chip(self, buf: Buffer) -> bool:
        before = buf.document.text_before_cursor
        if not self.registry or not before:
            return False
        trimmed = before[:-1] if before.endswith(" ") else before
        for chip in sorted(self.registry.keys(), key=len, reverse=True):
            if trimmed.endswith(chip):
                del_len = len(before) - (len(trimmed) - len(chip))
                buf.delete_before_cursor(del_len)
                self._invalidate()
                return True
        return False
