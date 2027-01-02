"""Auto-Vision local image handoff protocol: stream detection, safe loading, and follow-up builder."""

from __future__ import annotations

import base64
import mimetypes
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple
from urllib.parse import unquote

from bridge.media_store import (
    EXT_TO_MIME,
    MAX_INLINE_IMAGE_BYTES,
    MAX_TURN_MEDIA_COUNT,
    MAX_TURN_TOTAL_MEDIA_BYTES,
    SUPPORTED_IMAGE_EXTS,
)

AUTO_VISION_PROMPT_MARKER = "[Auto-Vision Local Image Protocol]"
AUTO_VISION_PROTOCOL_PROMPT = (
    f"{AUTO_VISION_PROMPT_MARKER}\n"
    "Because MCP tool responses cannot deliver image pixels directly to your vision, whenever you need to "
    "visually inspect a local image (e.g. textures, renders, concept art, or a screenshot you just captured "
    "of a frontend page / 3D scene via headless browser or script), do NOT guess its appearance or wait for "
    "the user to upload it manually. Output standalone line(s) in the exact format:\n"
    "[[VIEW_IMAGE: relative/or/absolute/path.png]]\n"
    "(one path per line, up to 10 images) and IMMEDIATELY stop your reply. The local bridge will automatically "
    "attach the requested image(s) in the next turn so you can see them and continue the task."
)

_VIEW_IMAGE_LINE_RE = re.compile(
    r"^\s*(?:[-*+]\s+)?\[\[\s*VIEW_IMAGE\s*:\s*(.+?)\s*\]\]\s*$",
    re.IGNORECASE,
)
_FENCE_OPEN_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")

DEFAULT_AUTO_VISION_POLICY: Dict[str, Any] = {
    "enabled": True,
    "auto_interrupt": True,
    "max_hops": 3,
    "collect_window_s": 1.2,
    "extra_roots": [],
}


def get_auto_vision_policy(state: Any) -> Dict[str, Any]:
    """Return normalized auto_vision configuration from BridgeState."""
    cfg = state.config.get("auto_vision") if isinstance(getattr(state, "config", None), dict) else None
    raw = cfg if isinstance(cfg, dict) else {}
    try:
        max_hops = max(1, min(8, int(raw.get("max_hops", DEFAULT_AUTO_VISION_POLICY["max_hops"]))))
    except Exception:
        max_hops = int(DEFAULT_AUTO_VISION_POLICY["max_hops"])
    try:
        collect_s = max(0.2, min(5.0, float(raw.get("collect_window_s", DEFAULT_AUTO_VISION_POLICY["collect_window_s"]))))
    except Exception:
        collect_s = float(DEFAULT_AUTO_VISION_POLICY["collect_window_s"])
    extra_roots_raw = raw.get("extra_roots")
    extra_roots = [str(p).strip() for p in extra_roots_raw if str(p or "").strip()] if isinstance(extra_roots_raw, list) else []
    return {
        "enabled": bool(raw.get("enabled", DEFAULT_AUTO_VISION_POLICY["enabled"])),
        "auto_interrupt": bool(raw.get("auto_interrupt", DEFAULT_AUTO_VISION_POLICY["auto_interrupt"])),
        "max_hops": max_hops,
        "collect_window_s": round(collect_s, 2),
        "extra_roots": extra_roots,
    }


def should_inject_vision_protocol(
    state: Any,
    *,
    directive_cmd: Optional[str],
    is_mcp_on: bool,
    perm_mode: str,
) -> bool:
    """Inject protocol once per conversation (turn 0 / post-handoff) when auto_vision & MCP are active."""
    policy = get_auto_vision_policy(state)
    if not policy["enabled"]:
        return False
    if directive_cmd in {"raw", "web"}:
        return False
    if not is_mcp_on or str(perm_mode or "").lower() == "readonly":
        return False
    sess = getattr(state, "session", None)
    if sess is not None and getattr(sess, "vision_protocol_injected", False):
        return False
    return True


def _clean_requested_path(raw: str) -> str:
    s = str(raw or "").strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in {"'", '"', "`"}:
        s = s[1:-1].strip()
    if s.lower().startswith("file:///"):
        decoded = unquote(s[8:])
        if os.name == "nt" and len(decoded) >= 2 and decoded[1] == ":":
            s = decoded
        else:
            s = "/" + decoded.lstrip("/")
    return s.strip()


def _parse_view_image_line(line: str) -> Optional[str]:
    m = _VIEW_IMAGE_LINE_RE.match(line)
    if not m:
        return None
    cleaned = _clean_requested_path(m.group(1))
    return cleaned or None


def _update_fence_state(line: str, fence: Optional[Tuple[str, int]]) -> Tuple[Optional[Tuple[str, int]], bool]:
    """Update CommonMark fenced code block state. Returns (new_fence, line_is_fence_delimiter)."""
    m = _FENCE_OPEN_RE.match(line)
    if not m:
        return fence, False
    marker = m.group(1)
    ch, n = marker[0], len(marker)
    rest = line[m.end():].strip()
    if fence is None:
        # Backtick info strings cannot contain backticks
        if ch == "`" and "`" in rest:
            return None, False
        return (ch, n), True
    f_ch, f_len = fence
    if ch == f_ch and n >= f_len and not rest:
        return None, True
    return fence, False


class VisionStreamDetector:
    """Incremental line-oriented detector for standalone [[VIEW_IMAGE: <path>]] markers outside code fences."""

    def __init__(self) -> None:
        self._buf: str = ""
        self._fence: Optional[Tuple[str, int]] = None
        self._requests: List[str] = []
        self._seen_keys: Set[str] = set()
        self._trailing_non_vision_chars: int = 0

    @property
    def requests(self) -> List[str]:
        return list(self._requests)

    @property
    def has_requests(self) -> bool:
        return bool(self._requests)

    @property
    def trailing_non_vision_chars(self) -> int:
        extra = 0
        if self._requests and self._buf:
            pending = self._buf.strip()
            if pending and not _parse_view_image_line(pending) and not pending.lstrip("-*+ \t").startswith("[["):
                extra = len(pending)
        return self._trailing_non_vision_chars + extra

    def should_trigger_stream_interrupt(
        self,
        *,
        is_task_mode: bool,
        allow_interrupt: bool,
        min_trailing_chars: int = 80,
    ) -> bool:
        """Only interrupt mid-stream in Chat mode when the model ignores STOP and keeps rambling."""
        if not allow_interrupt or is_task_mode or not self._requests:
            return False
        return self.trailing_non_vision_chars >= max(1, int(min_trailing_chars))

    def _record(self, path_str: str) -> bool:
        key = os.path.normcase(path_str)
        if key in self._seen_keys:
            return False
        self._seen_keys.add(key)
        self._requests.append(path_str)
        return True

    def _process_complete_line(self, line: str) -> List[str]:
        self._fence, is_delim = _update_fence_state(line, self._fence)
        if is_delim or self._fence is not None:
            if self._requests:
                self._trailing_non_vision_chars += len(line.strip())
            return []
        req = _parse_view_image_line(line)
        if req:
            return [req] if self._record(req) else []
        if self._requests:
            self._trailing_non_vision_chars += len(line.strip())
        return []

    def feed(self, delta: str) -> List[str]:
        """Feed a streaming text chunk; returns newly detected paths."""
        if not delta:
            return []
        newly: List[str] = []
        self._buf += delta
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            newly.extend(self._process_complete_line(line.rstrip("\r")))
        # Also detect an already-closed standalone [[VIEW_IMAGE: ...]] on the trailing unterminated line
        if self._fence is None and self._buf:
            pending_line = self._buf.rstrip("\r")
            req = _parse_view_image_line(pending_line)
            if req and self._record(req):
                newly.append(req)
        return newly

    def finalize(self, full_text: str = "") -> List[str]:
        """Flush buffered tail and merge with a full-text pass so trailing reflows are never missed."""
        if self._buf:
            self._process_complete_line(self._buf.rstrip("\r"))
            self._buf = ""
        if full_text:
            for req in extract_view_image_requests(full_text):
                self._record(req)
        return list(self._requests)


def extract_view_image_requests(text: str) -> List[str]:
    """Extract ordered, deduplicated [[VIEW_IMAGE: ...]] paths outside fenced code blocks."""
    if not text or "VIEW_IMAGE" not in text.upper():
        return []
    fence: Optional[Tuple[str, int]] = None
    out: List[str] = []
    seen: Set[str] = set()
    for raw_line in text.splitlines():
        fence, is_delim = _update_fence_state(raw_line, fence)
        if is_delim or fence is not None:
            continue
        req = _parse_view_image_line(raw_line)
        if req:
            key = os.path.normcase(req)
            if key not in seen:
                seen.add(key)
                out.append(req)
    return out


def _is_path_within(target: Path, root: Path) -> bool:
    try:
        t_norm = Path(os.path.normcase(str(target.resolve())))
        r_norm = Path(os.path.normcase(str(root.resolve())))
        return t_norm == r_norm or t_norm.is_relative_to(r_norm)
    except Exception:
        return False


def collect_allowed_vision_roots(state: Any, cli_cwd: str = "") -> List[Path]:
    """Collect deduplicated existing directories allowed for auto-vision image reads."""
    candidates: List[str] = []
    if cli_cwd and str(cli_cwd).strip():
        candidates.append(str(cli_cwd).strip())
    ext = state.get_active_extension() if hasattr(state, "get_active_extension") else None
    if ext is not None and hasattr(state, "get_conversation_workspace"):
        try:
            pid = getattr(ext, "profile_id", None) or state.active_profile_id()
            ws = state.get_conversation_workspace(pid, str(getattr(ext, "url", "") or ""))
            if ws:
                candidates.append(ws)
        except Exception:
            pass
    try:
        from .mcp_health import get_mcp_link_status
        mcp_st = get_mcp_link_status(state, probe_http=False, cli_cwd=cli_cwd)
        lsm_ws = str((mcp_st or {}).get("workspace_root") or "").strip()
        if lsm_ws:
            candidates.append(lsm_ws)
    except Exception:
        pass
    media_store = getattr(state, "media_store", None)
    if media_store is not None and getattr(media_store, "media_dir", None):
        candidates.append(str(media_store.media_dir))
    policy = get_auto_vision_policy(state)
    candidates.extend(policy.get("extra_roots") or [])

    roots: List[Path] = []
    seen: Set[str] = set()
    for raw in candidates:
        try:
            p = Path(raw).expanduser().resolve()
        except Exception:
            continue
        if not p.is_dir():
            continue
        k = os.path.normcase(str(p))
        if k not in seen:
            seen.add(k)
            roots.append(p)
    return roots


@dataclass
class VisionLoadResult:
    images: List[Dict[str, Any]] = field(default_factory=list)
    attached_labels: List[str] = field(default_factory=list)
    skipped_duplicates: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)


def _display_label(resolved: Path, roots: Sequence[Path]) -> str:
    for root in roots:
        if _is_path_within(resolved, root):
            try:
                rel = resolved.relative_to(root)
                return rel.as_posix()
            except Exception:
                pass
    return resolved.name


def resolve_and_load_vision_images(
    raw_paths: Sequence[str],
    *,
    state: Any,
    cli_cwd: str = "",
    seen_fingerprints: Optional[Set[Tuple[str, int, int]]] = None,
) -> VisionLoadResult:
    """Safely validate, deduplicate by (path, mtime_ns, size), and base64-encode requested local images."""
    res = VisionLoadResult()
    roots = collect_allowed_vision_roots(state, cli_cwd=cli_cwd)
    if not roots:
        for rp in raw_paths:
            res.errors.append(f"No authorized workspace root available for `{rp}`")
        return res

    total_bytes = 0
    seen_in_batch: Set[str] = set()
    for raw_p in raw_paths:
        cleaned = _clean_requested_path(raw_p)
        if not cleaned:
            continue
        if len(res.images) >= MAX_TURN_MEDIA_COUNT:
            res.errors.append(f"Too many images in one request (max {MAX_TURN_MEDIA_COUNT}): `{cleaned}`")
            continue

        cand_path: Optional[Path] = None
        p_in = Path(cleaned).expanduser()
        if p_in.is_absolute():
            cand_path = p_in
        else:
            for root in roots:
                try_p = root / p_in
                if try_p.exists() and try_p.is_file():
                    cand_path = try_p
                    break
            if cand_path is None:
                cand_path = roots[0] / p_in

        try:
            resolved = cand_path.resolve()
        except Exception as exc:
            res.errors.append(f"Invalid path `{cleaned}`: {exc}")
            continue

        if not any(_is_path_within(resolved, r) for r in roots):
            res.errors.append(f"Blocked (outside allowed workspace/media directories): `{cleaned}`")
            continue

        if not resolved.exists() or not resolved.is_file():
            res.errors.append(f"Image not found: `{cleaned}`")
            continue

        ext = resolved.suffix.lower()
        if ext not in SUPPORTED_IMAGE_EXTS:
            res.errors.append(f"Unsupported image extension `{ext or '(none)'}` (allowed: png/jpg/webp/gif): `{cleaned}`")
            continue

        norm_key = os.path.normcase(str(resolved))
        if norm_key in seen_in_batch:
            continue
        seen_in_batch.add(norm_key)

        try:
            st = resolved.stat()
        except OSError as exc:
            res.errors.append(f"Failed to stat `{cleaned}`: {exc}")
            continue

        if st.st_size <= 0:
            res.errors.append(f"Image file is empty: `{cleaned}`")
            continue
        if st.st_size > MAX_INLINE_IMAGE_BYTES:
            max_mb = MAX_INLINE_IMAGE_BYTES // (1024 * 1024)
            res.errors.append(f"Image too large ({st.st_size / (1024 * 1024):.1f} MB > {max_mb} MB): `{cleaned}`")
            continue
        if total_bytes + st.st_size > MAX_TURN_TOTAL_MEDIA_BYTES:
            max_t = MAX_TURN_TOTAL_MEDIA_BYTES // (1024 * 1024)
            res.errors.append(f"Total image payload exceeds {max_t} MB limit at `{cleaned}`")
            continue

        label = _display_label(resolved, roots)
        fp = (norm_key, int(st.st_mtime_ns), int(st.st_size))
        if seen_fingerprints is not None and fp in seen_fingerprints:
            res.skipped_duplicates.append(label)
            continue

        try:
            raw_bytes = resolved.read_bytes()
        except OSError as exc:
            res.errors.append(f"Failed to read `{cleaned}`: {exc}")
            continue

        mime_type = EXT_TO_MIME.get(ext) or mimetypes.guess_type(str(resolved))[0] or f"image/{ext.lstrip('.')}"
        if mime_type == "image/jpg":
            mime_type = "image/jpeg"
        total_bytes += len(raw_bytes)
        if seen_fingerprints is not None:
            seen_fingerprints.add(fp)

        res.images.append(
            {
                "mimeType": mime_type,
                "dataBase64": base64.b64encode(raw_bytes).decode("ascii"),
                "filename": resolved.name,
                "sourcePath": str(resolved),
                "sizeBytes": len(raw_bytes),
                "displayLabel": label,
            }
        )
        res.attached_labels.append(label)

    return res


def build_vision_followup_prompt(res: VisionLoadResult, *, hop: int, max_hops: int) -> str:
    """Build concise continuation prompt accompanying auto-attached local images."""
    lines: List[str] = []
    if res.images:
        lines.append(f"[Auto-Vision Attached Local Images ({hop}/{max_hops})]")
        for im in res.images:
            kb = max(1, int(round(int(im.get("sizeBytes") or 0) / 1024)))
            lbl = str(im.get("displayLabel") or im.get("filename") or "image")
            lines.append(f"- {lbl} ({kb} KB)")
    else:
        lines.append(f"[Auto-Vision Image Load Notice ({hop}/{max_hops})]")

    if res.skipped_duplicates:
        lines.append("\nUnchanged image(s) already shown earlier in this turn (not re-uploaded):")
        for lbl in res.skipped_duplicates:
            lines.append(f"- {lbl}")
    if res.errors:
        lines.append("\nCould not load:")
        for err in res.errors:
            lines.append(f"- {err}")

    if res.images:
        lines.append(
            "\nInspect the attached image(s) directly and continue completing the user's previous task. "
            "If you modify files/renders and need to inspect an updated image, you may emit [[VIEW_IMAGE: path]] again; "
            "otherwise finish and report your final result."
        )
    else:
        lines.append("\nPlease check the path(s) above or continue completing the user's previous task without those images.")
    return "\n".join(lines)
