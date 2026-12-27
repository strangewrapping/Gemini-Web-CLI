"""Native always-on-top (pin) window control for the companion mini-window."""

from __future__ import annotations

import base64
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List

_COMPANION_EXACT_TITLES = frozenset({"gemini 桥接", "gemini bridge", "gemini 网页桥接伴生窗"})


def _find_windows_pids_for_profile(profile_dir: str) -> set[int]:
    ps_code = (
        "$ErrorActionPreference = 'SilentlyContinue'\n"
        f"$target = '{profile_dir.replace(chr(39), chr(39) * 2)}'\n"
        "$targetRe = [regex]::Escape($target) + '(?=[\"\\s]|$)'\n"
        "Get-CimInstance Win32_Process -Filter \"Name='msedge.exe' OR Name='chrome.exe'\" | Where-Object {\n"
        "  $_.CommandLine -and ($_.CommandLine -imatch $targetRe) -and $_.CommandLine -notlike '*--type=*'\n"
        "} | ForEach-Object { Write-Output $_.ProcessId }\n"
    )
    try:
        encoded = base64.b64encode(ps_code.encode("utf-16-le")).decode("ascii")
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=6,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return {int(ln.strip()) for ln in (proc.stdout or "").splitlines() if ln.strip().isdigit()}
    except Exception:
        return set()


def _control_windows_companion_pin(companion_profile_dir: str, action: str) -> Dict[str, Any]:
    """Toggle/set/query Win32 WS_EX_TOPMOST on the companion mini-window using native user32."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    enum_proc_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [enum_proc_t, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetWindow.restype = wintypes.HWND
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.SetWindowPos.argtypes = [
        wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT,
    ]
    user32.SetWindowPos.restype = wintypes.BOOL

    get_wl = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
    get_wl.argtypes = [wintypes.HWND, ctypes.c_int]
    get_wl.restype = ctypes.c_ssize_t

    candidates: List[tuple[int, int, str]] = []

    def _cb(hwnd: int, _lp: int) -> bool:
        if user32.GetWindow(hwnd, 4) or not user32.IsWindowVisible(hwnd):
            return True
        tlen = user32.GetWindowTextLengthW(hwnd)
        if tlen <= 0:
            return True
        cls_buf = ctypes.create_unicode_buffer(128)
        user32.GetClassNameW(hwnd, cls_buf, 128)
        if cls_buf.value != "Chrome_WidgetWin_1":
            return True
        txt_buf = ctypes.create_unicode_buffer(tlen + 1)
        user32.GetWindowTextW(hwnd, txt_buf, tlen + 1)
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        candidates.append((int(hwnd), int(pid.value), txt_buf.value.strip()))
        return True

    user32.EnumWindows(enum_proc_t(_cb), 0)

    exact = [h for h, _p, title in candidates if title.lower() in _COMPANION_EXACT_TITLES]
    wins = exact
    if not wins:
        pids = _find_windows_pids_for_profile(companion_profile_dir)
        wins = [h for h, p, _title in candidates if p in pids]
    if not wins:
        wins = [h for h, _p, title in candidates if any(title.lower().startswith(pfx) for pfx in _COMPANION_EXACT_TITLES)]
    if not wins:
        return {"ok": False, "windows": 0, "pinned": False, "error": "未找到伴生小窗窗口（请先用 /ui 打开独立小窗）。"}

    gwl_exstyle, ws_ex_topmost = -20, 0x00000008
    is_top = lambda h: bool(int(get_wl(h, gwl_exstyle)) & ws_ex_topmost)
    any_pinned = any(is_top(h) for h in wins)
    if action == "status":
        return {"ok": True, "windows": len(wins), "pinned": any_pinned, "error": ""}

    want_pin = (action == "pin") or (action == "toggle" and not any_pinned)
    insert_after = ctypes.c_void_p(-1 if want_pin else -2)
    swp_flags = 0x0001 | 0x0002 | 0x0010  # SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE
    for h in wins:
        user32.SetWindowPos(h, insert_after, 0, 0, 0, 0, swp_flags)

    pinned_now = any(is_top(h) for h in wins)
    return {"ok": True, "windows": len(wins), "pinned": pinned_now, "error": ""}


def _control_linux_companion_pin(companion_profile_dir: str, action: str) -> Dict[str, Any]:
    from bridge.mac_proc import list_macos_browser_pids

    wmctrl_bin = shutil.which("wmctrl")
    if not wmctrl_bin:
        return {"ok": False, "windows": 0, "pinned": False, "error": "Install wmctrl to pin the companion window on Linux X11."}
    pids = set(list_macos_browser_pids(profile_dir=Path(companion_profile_dir)))
    if not pids:
        return {"ok": False, "windows": 0, "pinned": False, "error": "No companion window process found."}
    try:
        proc = subprocess.run([wmctrl_bin, "-lp"], capture_output=True, text=True, timeout=5)
        wids = [parts[0] for ln in (proc.stdout or "").splitlines() if len((parts := ln.split())) >= 3 and parts[2].isdigit() and int(parts[2]) in pids]
        if not wids:
            return {"ok": False, "windows": 0, "pinned": False, "error": "No controllable X11 companion window found."}
        if action == "status":
            return {"ok": True, "windows": len(wids), "pinned": False, "error": ""}
        op = "add,above" if action == "pin" else ("remove,above" if action == "unpin" else "toggle,above")
        for wid in wids:
            subprocess.run([wmctrl_bin, "-i", "-r", wid, "-b", op], capture_output=True, text=True, timeout=5)
        return {"ok": True, "windows": len(wids), "pinned": action != "unpin", "error": ""}
    except Exception as exc:
        return {"ok": False, "windows": 0, "pinned": False, "error": str(exc)}
