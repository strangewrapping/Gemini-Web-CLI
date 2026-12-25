"""Git pre-commit guard: block secrets and oversized source files (>20 KB / ~5,000 tokens)."""

from __future__ import annotations

import fnmatch
import subprocess
import sys
from pathlib import Path

MAX_BYTES = 20_000  # ~5,000 tokens (bytes // 4)

SENSITIVE_PATTERNS = (
    "secrets.json",
    "config.json",
    "extension/src/shared/bridge-bootstrap.js",
    "profiles/*",
    "logs/*",
    "media/*",
    "handoffs/*",
    "goals/*",
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
)

SKIP_SIZE_PATTERNS = (
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "poetry.lock",
    "uv.lock",
    "*.min.js",
    "*.min.css",
    "*.png",
    "*.jpg",
    "*.jpeg",
    "*.webp",
    "*.gif",
    "*.ico",
    "*.svg",
    "*.zip",
    "*.woff",
    "*.woff2",
    "*.ttf",
    "*.otf",
)


def _git_output(*args: str) -> bytes:
    return subprocess.check_output(["git", *args])


def _staged_files() -> list[str]:
    raw = _git_output("diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR")
    return [p for p in raw.decode("utf-8", errors="replace").split("\x00") if p]


def _staged_size(rel_path: str) -> int:
    # Read exact staged blob size from Git index (not working tree).
    out = _git_output("cat-file", "-s", f":{rel_path}")
    return int(out.decode("ascii").strip())


def _matches_any(path_posix: str, patterns: tuple[str, ...]) -> bool:
    name = Path(path_posix).name
    return any(fnmatch.fnmatch(path_posix, pat) or fnmatch.fnmatch(name, pat) for pat in patterns)


def main() -> int:
    files = _staged_files()
    if not files:
        return 0

    sensitive_hits: list[str] = []
    oversized_hits: list[tuple[str, int, int]] = []

    for rel in files:
        norm = rel.replace("\\", "/")
        if _matches_any(norm, SENSITIVE_PATTERNS):
            sensitive_hits.append(norm)
            continue
        if _matches_any(norm, SKIP_SIZE_PATTERNS):
            continue
        try:
            size = _staged_size(norm)
        except Exception:
            continue
        est_tokens = size // 4
        if size > MAX_BYTES:
            oversized_hits.append((norm, size, est_tokens))

    failed = False
    if sensitive_hits:
        failed = True
        print("\n[pre-commit] BLOCKED: Sensitive / runtime files must NEVER be committed:", file=sys.stderr)
        for p in sensitive_hits:
            print(f"  - {p}", file=sys.stderr)
        print("  Run `git reset HEAD <file>` and verify .gitignore.\n", file=sys.stderr)

    if oversized_hits:
        failed = True
        print(
            f"\n[pre-commit] BLOCKED: Staged file(s) exceed {MAX_BYTES:,} bytes (~5,000 tokens):",
            file=sys.stderr,
        )
        for p, size, toks in sorted(oversized_hits, key=lambda x: -x[1]):
            print(f"  - {p}: {size:,} bytes (~{toks:,} tokens)", file=sys.stderr)
        print(
            "  Please split oversized modules by responsibility into focused files (<20 KB each) "
            "before committing.\n",
            file=sys.stderr,
        )

    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
