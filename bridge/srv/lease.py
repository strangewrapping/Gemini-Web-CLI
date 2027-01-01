"""Lease watchdog, graceful shutdown trigger, and FastAPI lifespan background tasks."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("gemini_bridge")


def get_current_process_creation_time_100ns() -> Optional[int]:
    """Return Windows FILETIME creation timestamp (100ns ticks) for current process, or None on POSIX."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        c_time, e_time, k_time, u_time = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
        if kernel32.GetProcessTimes(kernel32.GetCurrentProcess(), ctypes.byref(c_time), ctypes.byref(e_time), ctypes.byref(k_time), ctypes.byref(u_time)):
            return (int(c_time.dwHighDateTime) << 32) | int(c_time.dwLowDateTime)
    except Exception:
        pass
    return None


def _is_lease_pid_alive(pid: int, expected_creation_time_100ns: Optional[int] = None) -> bool:
    try:
        pid_int = int(pid)
    except Exception:
        return False
    if pid_int <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, pid_int)
        if not handle:
            return False
        try:
            exit_code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)) or exit_code.value != 259:
                return False
            if expected_creation_time_100ns:
                c_time, e_time, k_time, u_time = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
                if kernel32.GetProcessTimes(handle, ctypes.byref(c_time), ctypes.byref(e_time), ctypes.byref(k_time), ctypes.byref(u_time)):
                    actual = (int(c_time.dwHighDateTime) << 32) | int(c_time.dwLowDateTime)
                    if actual != int(expected_creation_time_100ns):
                        return False
            return True
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid_int, 0)
        return True
    except OSError:
        return False


def _has_active_leases(state: Any, lease_file: Path, *, now: Optional[float] = None) -> bool:
    srv = sys.modules.get("bridge.server")
    pid_alive = getattr(srv, "_is_lease_pid_alive", _is_lease_pid_alive) if srv is not None else _is_lease_pid_alive
    now_ts = time.time() if now is None else float(now)
    if not lease_file.exists():
        return (now_ts - state.started_at) < 60.0
    try:
        raw = json.loads(lease_file.read_text(encoding="utf-8"))
    except Exception:
        return True
    if not isinstance(raw, dict):
        return True
    spawning = raw.get("spawning")
    if isinstance(spawning, dict):
        sp_pid = spawning.get("pid")
        if (now_ts - float(spawning.get("started_at") or 0.0)) < 35.0 and sp_pid and pid_alive(int(sp_pid), spawning.get("creation_time_100ns")):
            return True
    leases = raw.get("leases")
    if not isinstance(leases, dict):
        return False
    for entry in leases.values():
        if isinstance(entry, dict) and entry.get("pid") and pid_alive(int(entry["pid"]), entry.get("creation_time_100ns")):
            return True
    return False


def _trigger_graceful_shutdown(state: Any) -> None:
    state.shutdown_requested = True
    if callable(state.shutdown_callback):
        state.shutdown_callback()
        return
    if state.uvicorn_server is not None:
        state.uvicorn_server.should_exit = True
        return
    threading.Timer(0.25, lambda: os._exit(0)).start()


def make_lifespan(state: Any):
    @asynccontextmanager
    async def _lifespan(_app: Any):
        tasks: list[asyncio.Task[Any]] = []

        async def _usage_loop() -> None:
            while not state.shutdown_requested:
                interval = int((state.config.get("usage") or {}).get("auto_sync_interval_s") or 300)
                await asyncio.sleep(max(60, interval))
                if not bool((state.config.get("usage") or {}).get("auto_sync_enabled", False)):
                    continue
                ext = state.get_active_extension()
                if not ext or state.turn_lock.locked():
                    continue
                try:
                    await state.send_ext_request(ext, {"type": "FETCH_OFFICIAL_USAGE"}, timeout_s=35.0)
                except Exception as exc:
                    logger.debug("Periodic auto usage sync skipped: %s", exc)

        tasks.append(asyncio.create_task(_usage_loop()))

        lease_env = str(os.environ.get("GEMINI_BRIDGE_LEASE_FILE") or "").strip()
        if lease_env:
            lease_path = Path(lease_env)
            poll_s = max(1.0, float(os.environ.get("GEMINI_BRIDGE_LEASE_POLL_S") or 20.0))
            grace_s = max(1.0, float(os.environ.get("GEMINI_BRIDGE_LEASE_GRACE_S") or 30.0))

            async def _lease_watchdog() -> None:
                zero_since: Optional[float] = None
                while not state.shutdown_requested:
                    await asyncio.sleep(poll_s)
                    if state.turn_lock.locked() or _has_active_leases(state, lease_path):
                        zero_since = None
                        continue
                    now_mono = time.monotonic()
                    if zero_since is None:
                        zero_since = now_mono
                    elif (now_mono - zero_since) >= grace_s:
                        logger.info("Lease watchdog detected zero live leases in %s for %.1fs; shutting down.", lease_path, now_mono - zero_since)
                        _trigger_graceful_shutdown(state)
                        return

            tasks.append(asyncio.create_task(_lease_watchdog()))

        try:
            yield
        finally:
            for tk in tasks:
                tk.cancel()

    return _lifespan
