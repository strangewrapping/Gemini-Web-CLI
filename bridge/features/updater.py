"""Version constants and browser extension version-compatibility helpers."""

from __future__ import annotations

import re
from typing import Optional, Tuple

APP_VERSION = "1.5.24"
MIN_EXTENSION_VERSION = "1.3.23"

_SEMVER_PREFIX_RE = re.compile(r"^[vV]?\s*(\d+(?:\.\d+)*)")


def parse_semver(version: str) -> Tuple[int, ...]:
    """Extract numeric version tuple from strings like 'v1.5.14' or '1.3.14-bridge'."""
    if not version:
        return ()
    m = _SEMVER_PREFIX_RE.match(str(version).strip())
    if not m:
        return ()
    parts = [int(p) for p in m.group(1).split(".") if p.isdigit()]
    return tuple(parts)


def _compare_semver(a: Tuple[int, ...], b: Tuple[int, ...]) -> int:
    max_len = max(len(a), len(b))
    pa = a + (0,) * (max_len - len(a))
    pb = b + (0,) * (max_len - len(b))
    if pa > pb:
        return 1
    if pa < pb:
        return -1
    return 0


def is_newer_version(latest: str, current: str = APP_VERSION) -> bool:
    """Return True iff `latest` is strictly newer than `current`."""
    va = parse_semver(latest)
    vb = parse_semver(current)
    if not va or not vb:
        return False
    return _compare_semver(va, vb) > 0


def is_extension_outdated(
    ext_version: Optional[str],
    min_version: str = MIN_EXTENSION_VERSION,
) -> bool:
    """Return True when a connected extension reports a version older than `min_version`."""
    if not ext_version or ext_version == "unknown":
        return False
    v_ext = parse_semver(ext_version)
    v_min = parse_semver(min_version)
    if not v_ext or not v_min:
        return False
    return _compare_semver(v_ext, v_min) < 0
