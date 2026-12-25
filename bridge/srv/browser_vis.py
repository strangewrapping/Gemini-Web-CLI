"""Cross-platform browser window visibility controls (Win32, macOS AppleScript, Linux X11)."""

from __future__ import annotations

import base64
import logging
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List

from bridge.i18n import get_language, t

logger = logging.getLogger("gemini_bridge")


def _find_macos_browser_pids(profile_dir: str) -> List[int]:
    from bridge.mac_proc import find_browser_pids_from_ps

    try:
        proc = subprocess.run(["ps", "-ax", "-o", "pid=,command="], capture_output=True, text=True, timeout=5)
    except Exception as exc:
        logger.warning("Failed to list processes on macOS: %s", exc)
        return []
    return find_browser_pids_from_ps(proc.stdout or "", profile_dir=Path(profile_dir))


def _control_macos_browser_visibility(state: Any, profile_dir: str, action: str) -> Dict[str, Any]:
    pids = _find_macos_browser_pids(profile_dir)
    lang = get_language(state.config)
    if not pids:
        return {"ok": False, "windows": 0, "hidden": False, "error": t("srv.browser.no_proc", lang=lang)}

    pid_list_as = ", ".join(str(p) for p in pids)
    applescript = f"""
set targetPids to {{{pid_list_as}}}
set act to "{action}"
set matchedProcs to 0
set winCount to 0
set hiddenNow to false
tell application "System Events"
    set matchingProcesses to {{}}
    repeat with pidRef in targetPids
        set targetPid to contents of pidRef
        set matchingProcesses to matchingProcesses & (every application process whose unix id is targetPid)
    end repeat
    repeat with p in matchingProcesses
        set matchedProcs to matchedProcs + 1
        set isVis to visible of p
        if act is "hide" or (act is "toggle" and isVis is true) then
            set winCount to winCount + (count of windows of p)
            set visible of p to false
            set hiddenNow to true
        else
            set visible of p to true
            set frontmost of p to true
            set winCount to winCount + (count of windows of p)
            try
                repeat with w in windows of p
                    set pos to position of w
                    if (item 1 of pos) < -500 or (item 2 of pos) < -500 then
                        set position of w to {{120, 60}}
                    end if
                end repeat
            end try
            set hiddenNow to false
        end if
    end repeat
end tell
return "PROCS=" & matchedProcs & ";COUNT=" & winCount & ";HIDDEN=" & hiddenNow
"""
    try:
        proc = subprocess.run(["osascript", "-e", applescript], capture_output=True, text=True, timeout=10)
    except Exception as exc:
        return {"ok": False, "windows": 0, "hidden": False, "error": str(exc)}

    stderr = (proc.stderr or "").strip()
    if proc.returncode != 0:
        low_err = stderr.lower()
        if any(tok in low_err for tok in ("-1719", "-25211", "not allowed assistive access", "assistive", "1002")):
            return {"ok": False, "windows": 0, "hidden": False, "error": t("srv.browser.mac_accessibility", lang=lang)}
        if any(tok in low_err for tok in ("-1743", "not authorized to send apple events", "not permitted")):
            return {"ok": False, "windows": 0, "hidden": False, "error": t("srv.browser.mac_automation", lang=lang)}
        return {"ok": False, "windows": 0, "hidden": False, "error": stderr or f"osascript exited with code {proc.returncode}"}

    out = (proc.stdout or "").strip()
    m_procs, m_cnt, m_hid = re.search(r"PROCS=(\d+)", out), re.search(r"COUNT=(\d+)", out), re.search(r"HIDDEN=(true|false)", out, re.IGNORECASE)
    procs = int(m_procs.group(1)) if m_procs else (int(m_cnt.group(1)) if m_cnt else 0)
    win_count = int(m_cnt.group(1)) if m_cnt else 0
    hidden = (m_hid.group(1).lower() == "true") if m_hid else False
    if procs == 0:
        return {"ok": False, "windows": 0, "hidden": False, "error": t("srv.browser.mac_no_gui", lang=lang)}
    if win_count == 0:
        return {"ok": False, "windows": 0, "hidden": hidden, "error": t("srv.browser.mac_no_window", lang=lang)}
    return {"ok": True, "windows": win_count, "hidden": hidden, "error": ""}


def _control_linux_browser_visibility(profile_dir: str, action: str) -> Dict[str, Any]:
    from bridge.mac_proc import list_macos_browser_pids

    pids = list_macos_browser_pids(profile_dir=Path(profile_dir))
    if not pids:
        return {"ok": False, "windows": 0, "hidden": False, "error": "No matching Gemini browser process found for the active profile."}
    if os.environ.get("WAYLAND_DISPLAY", "").strip() and not os.environ.get("DISPLAY", "").strip():
        return {"ok": False, "windows": 0, "hidden": False, "error": "Window visibility control is not supported on pure Wayland sessions without an X11 DISPLAY."}

    xdotool_bin, wmctrl_bin = shutil.which("xdotool"), shutil.which("wmctrl")
    if not xdotool_bin and not wmctrl_bin:
        return {"ok": False, "windows": 0, "hidden": False, "error": "Neither xdotool nor wmctrl is installed. Install xdotool or wmctrl to control browser visibility on X11."}

    if xdotool_bin:
        wids: List[str] = []
        seen: set[str] = set()
        for pid in pids:
            try:
                proc = subprocess.run([xdotool_bin, "search", "--pid", str(pid)], capture_output=True, text=True, timeout=5)
            except Exception as exc:
                return {"ok": False, "windows": 0, "hidden": False, "error": str(exc)}
            for line in (proc.stdout or "").splitlines():
                wid = line.strip()
                if wid and wid not in seen:
                    seen.add(wid)
                    wids.append(wid)
        if not wids:
            return {"ok": False, "windows": 0, "hidden": False, "error": "Browser process is running, but no controllable X11 window was found."}
        resolved_action = action
        if action == "toggle":
            xprop_bin = shutil.which("xprop")
            is_hidden = False
            if xprop_bin:
                try:
                    xp = subprocess.run([xprop_bin, "-id", wids[0], "_NET_WM_STATE"], capture_output=True, text=True, timeout=3)
                    is_hidden = "_NET_WM_STATE_HIDDEN" in (xp.stdout or "")
                except Exception:
                    pass
            resolved_action = "show" if is_hidden else "hide"
        for wid in wids:
            try:
                if resolved_action == "hide":
                    subprocess.run([xdotool_bin, "windowminimize", wid], capture_output=True, text=True, timeout=5)
                else:
                    subprocess.run([xdotool_bin, "windowmap", wid], capture_output=True, text=True, timeout=5)
                    subprocess.run([xdotool_bin, "windowactivate", wid], capture_output=True, text=True, timeout=5)
            except Exception as exc:
                return {"ok": False, "windows": 0, "hidden": False, "error": str(exc)}
        return {"ok": True, "windows": len(wids), "hidden": resolved_action == "hide", "error": ""}

    assert wmctrl_bin is not None
    try:
        proc = subprocess.run([wmctrl_bin, "-lp"], capture_output=True, text=True, timeout=5)
    except Exception as exc:
        return {"ok": False, "windows": 0, "hidden": False, "error": str(exc)}
    pid_set = set(pids)
    wids = [parts[0] for ln in (proc.stdout or "").splitlines() if len((parts := ln.split())) >= 3 and parts[2].isdigit() and int(parts[2]) in pid_set]
    if not wids:
        return {"ok": False, "windows": 0, "hidden": False, "error": "Browser process is running, but no controllable X11 window was found."}
    resolved_action = "hide" if action == "toggle" else action
    for wid in wids:
        try:
            if resolved_action == "hide":
                subprocess.run([wmctrl_bin, "-i", "-r", wid, "-b", "add,hidden"], capture_output=True, text=True, timeout=5)
            else:
                subprocess.run([wmctrl_bin, "-i", "-r", wid, "-b", "remove,hidden"], capture_output=True, text=True, timeout=5)
                subprocess.run([wmctrl_bin, "-i", "-a", wid], capture_output=True, text=True, timeout=5)
        except Exception as exc:
            return {"ok": False, "windows": 0, "hidden": False, "error": str(exc)}
    return {"ok": True, "windows": len(wids), "hidden": resolved_action == "hide", "error": ""}


def _control_windows_browser_visibility(profile_dir: str, action: str) -> Dict[str, Any]:
    ps_code = f"""
$ErrorActionPreference = 'SilentlyContinue'
Add-Type @"
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
public class WinVis {{
    public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
    [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr hWnd, IntPtr hWndInsertAfter, int X, int Y, int cx, int cy, uint uFlags);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
    [DllImport("user32.dll", EntryPoint="GetWindowLongPtr")] public static extern IntPtr GetWindowLongPtr64(IntPtr hWnd, int nIndex);
    [DllImport("user32.dll", EntryPoint="SetWindowLongPtr")] public static extern IntPtr SetWindowLongPtr64(IntPtr hWnd, int nIndex, IntPtr dwNewLong);
    [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowTextLength(IntPtr hWnd);
    [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowText(IntPtr hWnd, StringBuilder lpString, int nMaxCount);
    [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetClassName(IntPtr hWnd, StringBuilder lpClassName, int nMaxCount);
    [DllImport("user32.dll")] public static extern IntPtr GetWindow(IntPtr hWnd, uint uCmd);
    public struct RECT {{ public int Left; public int Top; public int Right; public int Bottom; }}
    public static void SetTaskbarVisible(IntPtr hWnd, bool showOnTaskbar) {{
        long ex = GetWindowLongPtr64(hWnd, -20).ToInt64();
        ex = showOnTaskbar ? ((ex & ~0x80L) | 0x40000L) : ((ex & ~0x40000L) | 0x80L);
        ShowWindow(hWnd, 0);
        SetWindowLongPtr64(hWnd, -20, new IntPtr(ex));
        ShowWindow(hWnd, showOnTaskbar ? 9 : 4);
    }}
    public static List<IntPtr> FindForPids(HashSet<uint> pids) {{
        var res = new List<IntPtr>();
        EnumWindows((hWnd, lp) => {{
            uint pid; GetWindowThreadProcessId(hWnd, out pid);
            if (pids.Contains(pid) && GetWindow(hWnd, 4) == IntPtr.Zero && GetWindowTextLength(hWnd) > 0) {{
                var cls = new StringBuilder(128); GetClassName(hWnd, cls, cls.Capacity);
                if (!string.Equals(cls.ToString(), "Chrome_WidgetWin_1", StringComparison.Ordinal)) return true;
                if ((GetWindowLongPtr64(hWnd, -16).ToInt64() & 0x00C00000L) != 0x00C00000L) return true;
                var title = new StringBuilder(256); GetWindowText(hWnd, title, title.Capacity);
                var ts = title.ToString();
                if (ts.IndexOf("UIProxy", StringComparison.OrdinalIgnoreCase) >= 0 || ts.IndexOf("Default IME", StringComparison.OrdinalIgnoreCase) >= 0 || ts.IndexOf("MSCTFIME", StringComparison.OrdinalIgnoreCase) >= 0) return true;
                res.Add(hWnd);
            }}
            return true;
        }}, IntPtr.Zero);
        return res;
    }}
}}
"@
$target = '{profile_dir.replace("'", "''")}'
$targetRe = [regex]::Escape($target) + '(?=["\\s]|$)'
$pids = New-Object 'System.Collections.Generic.HashSet[uint32]'
Get-CimInstance Win32_Process -Filter "Name='msedge.exe' OR Name='chrome.exe'" | Where-Object {{
    $_.CommandLine -and ($_.CommandLine -imatch $targetRe) -and $_.CommandLine -notlike '*--type=*'
}} | ForEach-Object {{ [void]$pids.Add([uint32]$_.ProcessId) }}
$wins = [WinVis]::FindForPids($pids)
$act = '{action}'
$shouldHide = ($act -eq 'hide')
if ($act -eq 'toggle') {{
    $anyOnScreen = $false
    foreach ($h in $wins) {{
        $r = New-Object WinVis+RECT; [void][WinVis]::GetWindowRect($h, [ref]$r)
        if ((-not (($r.Left -lt -2000) -and ($r.Top -lt -2000))) -and [WinVis]::IsWindowVisible($h)) {{ $anyOnScreen = $true; break }}
    }}
    $shouldHide = $anyOnScreen
}}
$hiddenNow = $false
foreach ($h in $wins) {{
    if ($shouldHide) {{
        [WinVis]::SetTaskbarVisible($h, $false)
        [void][WinVis]::SetWindowPos($h, [IntPtr]::Zero, -2400, -2400, 1280, 900, 0x0014)
        $hiddenNow = $true
    }} else {{
        [WinVis]::SetTaskbarVisible($h, $true)
        [void][WinVis]::SetWindowPos($h, [IntPtr]::Zero, 120, 60, 1280, 900, 0x0040)
        [void][WinVis]::SetForegroundWindow($h)
        $hiddenNow = $false
    }}
}}
Write-Output ("COUNT=" + $wins.Count + ";HIDDEN=" + $hiddenNow)
"""
    try:
        encoded = base64.b64encode(ps_code.encode("utf-16-le")).decode("ascii")
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        out = (proc.stdout or "").strip()
        m_cnt, m_hid = re.search(r"COUNT=(\d+)", out), re.search(r"HIDDEN=(True|False)", out, re.IGNORECASE)
        count = int(m_cnt.group(1)) if m_cnt else 0
        hidden = (m_hid.group(1).lower() == "true") if m_hid else False
        return {"ok": count > 0, "windows": count, "hidden": hidden, "error": "" if count > 0 else "No matching Gemini browser window found."}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
