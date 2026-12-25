"""Local read-only context injection for @file:<path>, @dir:<path>, @repo, and @git mentions.

Allows users to feed local source files, entire directories/repositories (for 1M
long-context architecture analysis), or Git working-tree status/diff directly into
Gemini Web prompts without configuring any MCP server or write tools.
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass, field
from os.path import expanduser
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from bridge.i18n import t

_FILE_MENTION_RE = re.compile(
    r'@file:(?:"([^"]+)"|\'([^\']+)\'|((?:\\.|[^\s\\])+))',
    re.IGNORECASE,
)
_DIR_MENTION_RE = re.compile(
    r'@dir:(?:"([^"]+)"|\'([^\']+)\'|((?:\\.|[^\s\\])+))',
    re.IGNORECASE,
)
_POSIX_SHELL_UNESCAPE_RE = re.compile(r'\\([ \t\'"()\[\]&;<>|*?$`!])')
_GIT_MENTION_RE = re.compile(r"(?<!\S)@git(?!\S)", re.IGNORECASE)
_REPO_MENTION_RE = re.compile(r"(?<!\S)@repo(?!\S)", re.IGNORECASE)

DEFAULT_MAX_FILE_BYTES = 128_000
DEFAULT_MAX_GIT_CHARS = 32_000
DEFAULT_MAX_PACK_BYTES = 450_000
DEFAULT_MAX_PACK_FILES = 120
DEFAULT_MAX_PACK_FILE_BYTES = 64_000
LOCAL_CONTEXT_SEPARATOR = "\n\n---\n[Local Context Attached by CLI]\n\n"

_EXCLUDED_DIR_NAMES = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "node_modules",
        "venv",
        ".venv",
        "env",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".tox",
        "dist",
        "build",
        "out",
        "target",
        ".next",
        ".nuxt",
        ".turbo",
        ".cache",
        "coverage",
        "profiles",
        "logs",
        "media",
        "handoffs",
        "goals",
        ".idea",
        ".vscode",
        "vendor",
        "bower_components",
        "extension-firefox",
    }
)

_SKIPPED_PACK_FILENAMES = frozenset(
    {
        "package-lock.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "poetry.lock",
        "cargo.lock",
        "composer.lock",
        "gemfile.lock",
    }
)

_BINARY_EXTS = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".ico",
        ".bmp",
        ".tiff",
        ".pdf",
        ".zip",
        ".tar",
        ".gz",
        ".bz2",
        ".xz",
        ".7z",
        ".rar",
        ".exe",
        ".dll",
        ".so",
        ".dylib",
        ".woff",
        ".woff2",
        ".ttf",
        ".eot",
        ".otf",
        ".mp4",
        ".mp3",
        ".wav",
        ".webm",
        ".mov",
        ".avi",
        ".pyc",
        ".pyo",
        ".class",
        ".jar",
        ".wasm",
        ".bin",
        ".dat",
        ".lnk",
    }
)

_SENSITIVE_EXACT_NAMES = frozenset(
    {
        ".env",
        "secrets.json",
        "secrets.env",
        "secrets.yaml",
        "secrets.yml",
        "secrets.toml",
        "mesh.config.json",
        "config.toml",
        "bridge-bootstrap.js",
        "id_rsa",
        "id_ed25519",
        "id_ecdsa",
        "id_dsa",
        ".npmrc",
        ".pypirc",
        ".netrc",
    }
)

_SENSITIVE_EXTS = frozenset(
    {
        ".env",
        ".pem",
        ".key",
        ".p12",
        ".pfx",
        ".jks",
        ".keystore",
        ".sqlite",
        ".sqlite3",
        ".db",
    }
)

_SENSITIVE_SUBSTRINGS = ("secret", "credential", "cookies", "private_key", "private-key")
_SENSITIVE_DATA_EXTS = frozenset({".json", ".yaml", ".yml", ".toml", ".ini", ".txt", ".cfg", ".conf", ""})


def is_sensitive_path(path: Path) -> bool:
    """Return True if a path looks like credentials, keys, cookies, or local secret configs."""
    parts_low = [p.lower() for p in path.parts]
    if "profiles" in parts_low:
        return True
    name = path.name.lower()
    if name in _SENSITIVE_EXACT_NAMES:
        return True
    if name.startswith(".env.") or name.startswith("secrets."):
        return True
    suffix = path.suffix.lower()
    if suffix in _SENSITIVE_EXTS:
        return True
    if suffix in _SENSITIVE_DATA_EXTS and any(tok in name for tok in _SENSITIVE_SUBSTRINGS):
        return True
    return False


def _is_skipped_pack_file(path: Path) -> bool:
    name = path.name.lower()
    if name in _SKIPPED_PACK_FILENAMES:
        return True
    if name.endswith(".min.js") or name.endswith(".min.css") or name.endswith(".map"):
        return True
    if path.suffix.lower() in _BINARY_EXTS:
        return True
    return False


@dataclass
class MentionResult:
    prompt: str
    injected_files: List[str] = field(default_factory=list)
    injected_dirs: List[str] = field(default_factory=list)
    injected_git: bool = False
    packed_file_count: int = 0
    packed_bytes: int = 0
    skipped_sensitive_count: int = 0
    warnings: List[str] = field(default_factory=list)


def _is_probably_binary(raw: bytes) -> bool:
    sample = raw[:4096]
    return b"\x00" in sample


def _run_git(cwd: Path, args: List[str], timeout_s: int = 8) -> Tuple[int, str]:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        out = (proc.stdout or "").strip()
        err = (proc.stderr or "").strip()
        return proc.returncode, out if out else err
    except FileNotFoundError:
        return 127, "git executable not found on PATH"
    except Exception as exc:
        return 1, str(exc)


def collect_git_context(cwd: Path, max_chars: int = DEFAULT_MAX_GIT_CHARS) -> Tuple[bool, str]:
    """Return (ok, formatted_markdown_or_error) for current Git working tree."""
    rc, top = _run_git(cwd, ["rev-parse", "--show-toplevel"])
    if rc != 0:
        return False, f"Not inside a Git repository ({top})"

    _, branch = _run_git(cwd, ["rev-parse", "--abbrev-ref", "HEAD"])
    _, status = _run_git(cwd, ["status", "-sb"])
    _, diff_unstaged = _run_git(cwd, ["diff", "--no-color"])
    _, diff_staged = _run_git(cwd, ["diff", "--cached", "--no-color"])

    sections = [
        f"### Git Context (`{branch}`)",
        "```text\n" + (status or "(clean)") + "\n```",
    ]
    if diff_staged:
        sections.append("#### Staged Diff\n```diff\n" + diff_staged + "\n```")
    if diff_unstaged:
        sections.append("#### Unstaged Diff\n```diff\n" + diff_unstaged + "\n```")
    if not diff_staged and not diff_unstaged:
        sections.append("_Working tree has no tracked diffs._")

    body = "\n\n".join(sections)
    if len(body) > max_chars:
        body = body[:max_chars] + f"\n\n... [truncated git context at {max_chars} chars]"
    return True, body


def _discover_directory_files(target_dir: Path) -> List[Path]:
    """List candidate files under target_dir, respecting .gitignore when inside a Git repo."""
    rc, _ = _run_git(target_dir, ["rev-parse", "--show-toplevel"])
    if rc == 0:
        rc_ls, out = _run_git(
            target_dir,
            ["ls-files", "--cached", "--others", "--exclude-standard", "-z"],
            timeout_s=12,
        )
        if rc_ls == 0 and out:
            found: List[Path] = []
            for rel in out.split("\x00"):
                rel = rel.strip()
                if not rel:
                    continue
                p = (target_dir / rel).resolve()
                try:
                    p.relative_to(target_dir)
                except Exception:
                    continue
                if p.is_file():
                    if any(part.lower() in _EXCLUDED_DIR_NAMES for part in p.relative_to(target_dir).parts[:-1]):
                        continue
                    found.append(p)
            return sorted(set(found), key=lambda x: str(x).lower())

    found_walk: List[Path] = []
    for root, dirs, files in os.walk(target_dir):
        dirs[:] = sorted(d for d in dirs if d.lower() not in _EXCLUDED_DIR_NAMES)
        root_p = Path(root)
        for fname in sorted(files):
            fp = (root_p / fname).resolve()
            if fp.is_file():
                found_walk.append(fp)
    return found_walk


def pack_directory_context(
    target_dir: Path,
    *,
    cwd: Optional[Path] = None,
    max_total_bytes: int = DEFAULT_MAX_PACK_BYTES,
    max_files: int = DEFAULT_MAX_PACK_FILES,
    max_file_bytes: int = DEFAULT_MAX_PACK_FILE_BYTES,
) -> Tuple[bool, str, Dict[str, int]]:
    """Read-only pack of directory tree + text source files with strict secret exclusion."""
    resolved = target_dir.resolve()
    if not resolved.exists() or not resolved.is_dir():
        return False, f"Directory not found: `{target_dir}`", {}

    candidates = _discover_directory_files(resolved)
    packed_blocks: List[str] = []
    included_rels: List[str] = []
    total_bytes = 0
    skipped_sensitive = 0
    skipped_binary_or_junk = 0
    skipped_budget = 0

    for fp in candidates:
        try:
            rel_inside = fp.relative_to(resolved)
        except Exception:
            continue
        if is_sensitive_path(rel_inside) or is_sensitive_path(fp):
            skipped_sensitive += 1
            continue
        if _is_skipped_pack_file(fp):
            skipped_binary_or_junk += 1
            continue
        if len(included_rels) >= max_files or total_bytes >= max_total_bytes:
            skipped_budget += 1
            continue

        try:
            raw = fp.read_bytes()
        except OSError:
            continue
        if not raw:
            continue
        if _is_probably_binary(raw):
            skipped_binary_or_junk += 1
            continue

        remaining = max_total_bytes - total_bytes
        cap = min(max_file_bytes, remaining)
        if cap <= 0:
            skipped_budget += 1
            continue

        truncated = False
        if len(raw) > cap:
            raw = raw[:cap]
            truncated = True

        text = raw.decode("utf-8", errors="replace")
        lang = fp.suffix.lstrip(".").lower()
        rel_str = rel_inside.as_posix()
        note = f"\n... [truncated at {cap} bytes]" if truncated else ""
        packed_blocks.append(f"### File: `{rel_str}`\n```{lang}\n{text}{note}\n```")
        included_rels.append(rel_str)
        total_bytes += len(raw)

    if not included_rels:
        return (
            False,
            f"No readable source files found in `{resolved}` (skipped sensitive={skipped_sensitive}, binary/ignored={skipped_binary_or_junk}).",
            {
                "files": 0,
                "bytes": 0,
                "skipped_sensitive": skipped_sensitive,
                "skipped_binary_or_junk": skipped_binary_or_junk,
                "skipped_budget": skipped_budget,
            },
        )

    label = str(resolved)
    if cwd is not None:
        try:
            rel_dir = resolved.relative_to(cwd.resolve())
            label = "." if str(rel_dir) == "." else rel_dir.as_posix()
        except Exception:
            pass

    meta_parts = [f"{len(included_rels)} files", f"~{max(1, total_bytes // 1024)} KB"]
    if skipped_sensitive:
        meta_parts.append(f"excluded {skipped_sensitive} sensitive/secret file(s)")
    if skipped_budget:
        meta_parts.append(f"omitted {skipped_budget} additional file(s) due to {max_total_bytes // 1024} KB / {max_files} file cap")

    tree_section = (
        f"### Read-Only Codebase Snapshot: `{label}` ({', '.join(meta_parts)})\n"
        "```text\n"
        + "\n".join(included_rels)
        + "\n```"
    )
    body = tree_section + "\n\n" + "\n\n".join(packed_blocks)
    return (
        True,
        body,
        {
            "files": len(included_rels),
            "bytes": total_bytes,
            "skipped_sensitive": skipped_sensitive,
            "skipped_binary_or_junk": skipped_binary_or_junk,
            "skipped_budget": skipped_budget,
        },
    )


def _resolve_mention_path(raw_path: str, cwd: Path, *, unquoted: bool) -> Optional[Path]:
    expanded_path = expanduser(raw_path)
    if raw_path.startswith("~") and expanded_path == raw_path:
        return None
    candidate = Path(expanded_path)
    resolved = candidate if candidate.is_absolute() else (cwd / candidate)
    try:
        resolved = resolved.resolve()
    except Exception:
        pass
    if not resolved.exists() and unquoted and "\\" in raw_path:
        unescaped = _POSIX_SHELL_UNESCAPE_RE.sub(r"\1", raw_path)
        alt_cand = Path(expanduser(unescaped))
        alt_res = alt_cand if alt_cand.is_absolute() else (cwd / alt_cand)
        try:
            alt_res = alt_res.resolve()
        except Exception:
            pass
        if alt_res.exists():
            resolved = alt_res
    return resolved


def expand_prompt_mentions(
    prompt: str,
    cwd: Path,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
    max_git_chars: int = DEFAULT_MAX_GIT_CHARS,
    max_pack_bytes: int = DEFAULT_MAX_PACK_BYTES,
    max_pack_files: int = DEFAULT_MAX_PACK_FILES,
) -> MentionResult:
    """Expand @file:<path>, @dir:<path>, @repo, and @git tokens into structured read-only context blocks."""
    result = MentionResult(prompt=prompt)
    blocks: List[str] = []
    seen_files: set[Path] = set()
    seen_dirs: set[Path] = set()

    def _replace_file(match: re.Match[str]) -> str:
        quoted = match.group(1) or match.group(2)
        unquoted = match.group(3)
        raw_path = (quoted or unquoted or "").strip()
        if not raw_path:
            return match.group(0)
        resolved = _resolve_mention_path(raw_path, cwd, unquoted=bool(unquoted))
        if resolved is None or not resolved.exists() or not resolved.is_file():
            result.warnings.append(t("feat.ctx.file_not_found", path=raw_path))
            return match.group(0)
        if is_sensitive_path(resolved):
            result.skipped_sensitive_count += 1
            result.warnings.append(f"Skipped sensitive/credential file for safety: `{raw_path}`")
            return match.group(0)
        if resolved in seen_files:
            return f"`{raw_path}`"
        seen_files.add(resolved)
        try:
            data = resolved.read_bytes()
        except Exception as exc:
            result.warnings.append(t("feat.ctx.file_read_failed", path=raw_path, exc=exc))
            return match.group(0)
        if _is_probably_binary(data):
            result.warnings.append(t("feat.ctx.file_binary_skipped", path=raw_path))
            return match.group(0)

        truncated = False
        if len(data) > max_file_bytes:
            data = data[:max_file_bytes]
            truncated = True
        text = data.decode("utf-8", errors="replace")
        lang = resolved.suffix.lstrip(".").lower()
        note = f"\n... [truncated at {max_file_bytes} bytes]" if truncated else ""
        try:
            rel = str(resolved.relative_to(cwd.resolve()))
        except Exception:
            rel = str(resolved)
        blocks.append(f"### File: `{rel}`\n```{lang}\n{text}{note}\n```")
        result.injected_files.append(rel)
        return f"`{rel}`"

    def _attach_dir(target: Path, display_tag: str) -> bool:
        resolved = target.resolve()
        if resolved in seen_dirs:
            return True
        seen_dirs.add(resolved)
        remaining_bytes = max(32_000, max_pack_bytes - result.packed_bytes)
        ok, packed_md, stats = pack_directory_context(
            resolved,
            cwd=cwd,
            max_total_bytes=remaining_bytes,
            max_files=max_pack_files,
        )
        result.skipped_sensitive_count += int(stats.get("skipped_sensitive") or 0)
        if not ok:
            result.warnings.append(packed_md)
            return False
        blocks.append(packed_md)
        result.injected_dirs.append(display_tag)
        result.packed_file_count += int(stats.get("files") or 0)
        result.packed_bytes += int(stats.get("bytes") or 0)
        return True

    def _replace_dir(match: re.Match[str]) -> str:
        quoted = match.group(1) or match.group(2)
        unquoted = match.group(3)
        raw_path = (quoted or unquoted or "").strip()
        if not raw_path:
            return match.group(0)
        resolved = _resolve_mention_path(raw_path, cwd, unquoted=bool(unquoted))
        if resolved is None or not resolved.exists() or not resolved.is_dir():
            result.warnings.append(f"Directory not found: `{raw_path}`")
            return match.group(0)
        try:
            rel = str(resolved.relative_to(cwd.resolve()))
        except Exception:
            rel = str(resolved)
        if not _attach_dir(resolved, f"@dir:{rel}"):
            return match.group(0)
        return f"`{rel}/`"

    cleaned = _FILE_MENTION_RE.sub(_replace_file, prompt)
    cleaned = _DIR_MENTION_RE.sub(_replace_dir, cleaned)

    if _REPO_MENTION_RE.search(cleaned):
        if _attach_dir(cwd, "@repo"):
            cleaned = _REPO_MENTION_RE.sub("the attached codebase snapshot", cleaned)

    if _GIT_MENTION_RE.search(cleaned):
        ok, git_block = collect_git_context(cwd, max_chars=max_git_chars)
        if ok:
            blocks.append(git_block)
            result.injected_git = True
            cleaned = _GIT_MENTION_RE.sub("the attached Git status & diff", cleaned)
        else:
            result.warnings.append(t("feat.ctx.git_skipped", reason=git_block))

    if blocks:
        context_blob = "\n\n".join(blocks)
        result.prompt = f"{cleaned.strip()}{LOCAL_CONTEXT_SEPARATOR}{context_blob}"
    else:
        result.prompt = cleaned
    return result
