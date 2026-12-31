"""Standalone Local Shell MCP (/mcp, /lsm) and workspace (/cd, /pwd) handlers."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
from os.path import expanduser
from pathlib import Path
from typing import Any, List

from rich.console import Console
from rich.panel import Panel

from bridge.constants import get_lsm_standalone_root

from .context_inject import _run_git

_SENSITIVE_LINE_RE = re.compile(r"(?:token|secret|pin|bearer|authorization|password)", re.IGNORECASE)


def copy_to_clipboard(text: str) -> bool:
    try:
        if os.name == "nt":
            proc = subprocess.run(
                ["clip.exe"],
                input=text.encode("utf-8"),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return proc.returncode == 0
    except Exception:
        pass
    return False


def print_workspace(cwd: Path, console: Console) -> None:
    rc, branch = _run_git(cwd, ["rev-parse", "--abbrev-ref", "HEAD"])
    git_suffix = f"  [#c084fc](git: {branch})[/]" if rc == 0 and branch else ""
    console.print(f"[bold #60a5fa]Workspace:[/] [#e2e8f0]{cwd}[/]{git_suffix}")


def _run_ps1_quiet(args: List[str], timeout_s: int = 60) -> subprocess.CompletedProcess[str]:
    """Run a PowerShell helper with file-backed stdio so grandchild daemons never deadlock pipe EOF or corrupt TUI."""
    out_fd, out_path = tempfile.mkstemp(prefix="gwb_ps_out_", suffix=".log")
    err_fd, err_path = tempfile.mkstemp(prefix="gwb_ps_err_", suffix=".log")
    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        with os.fdopen(out_fd, "wb") as out_f, os.fdopen(err_fd, "wb") as err_f:
            proc = subprocess.Popen(args, stdout=out_f, stderr=err_f, **kwargs)
            try:
                rc = proc.wait(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                except Exception:
                    pass
                raise
        stdout_txt = Path(out_path).read_text(encoding="utf-8", errors="replace") if Path(out_path).exists() else ""
        stderr_txt = Path(err_path).read_text(encoding="utf-8", errors="replace") if Path(err_path).exists() else ""
        return subprocess.CompletedProcess(args=args, returncode=rc, stdout=stdout_txt, stderr=stderr_txt)
    finally:
        for tmp_p in (out_path, err_path):
            try:
                Path(tmp_p).unlink(missing_ok=True)
            except OSError:
                pass


def _safe_error_tail(proc: subprocess.CompletedProcess[str], max_lines: int = 4) -> str:
    raw = ((proc.stderr or "") + "\n" + (proc.stdout or "")).splitlines()
    safe = [ln.strip() for ln in raw if ln.strip() and not _SENSITIVE_LINE_RE.search(ln)]
    return "\n".join(safe[-max_lines:])


def handle_lsm_command(
    cwd: Path,
    arg: str,
    console: Console,
    *,
    client: Any = None,
    base_url: str = "",
) -> None:
    lsm_base = get_lsm_standalone_root() or Path(r"D:\LSM-Standalone")
    sess_path = lsm_base / "runtime" / "session.json"
    tok_path = lsm_base / "runtime" / "current-bearer.token"
    sec_path = lsm_base / "secrets.json"
    start_ps1 = lsm_base / "Start-Solo-MCP.ps1"
    stop_ps1 = lsm_base / "Stop-Solo-MCP.ps1"

    parts = (arg or "status").strip().split(None, 1)
    sub = parts[0].lower() if parts else "status"
    sub_arg = parts[1].strip().lower() if len(parts) > 1 else ""

    if sub in {"on", "off"}:
        want_on = sub == "on"
        if client is None or not base_url:
            console.print("[#ef4444]桥接客户端未就绪，无法切换 MCP 总开关。[/]")
            return
        try:
            rcfg = client.post(f"{base_url}/api/config", json={"mcp_prefix": {"enabled": want_on}}, timeout=6.0)
            if rcfg.status_code != 200:
                console.print(f"[#ef4444]切换失败 (HTTP {rcfg.status_code})[/]")
                return
            if want_on:
                console.print("[#22c55e]✓ 已开启 MCP 总开关[/] [#94a3b8]· 正在实测本机、隧道与 Gemini 网页 @ 列表...[/]")
                sub = "check"
            else:
                console.print("[#94a3b8]✓ 已关闭 MCP 总开关（普通对话与底栏不再触发 MCP，随时可用 /mcp on 或 /ui 重新打开）。[/]")
                return
        except Exception as exc:
            console.print(f"[#ef4444]切换失败: {exc}[/]")
            return

    if sub in {"check", "probe"}:
        if client is None or not base_url:
            console.print("[#ef4444]桥接客户端未就绪，无法执行 MCP 实测。[/]")
            return
        console.print("[#60a5fa]正在实测三段链路（本机 LSM / 公网隧道 / Gemini 网页 @ 列表）...[/]")
        try:
            rp = client.post(f"{base_url}/api/mcp/probe", json={"cwd": str(cwd)}, timeout=14.0)
            if rp.status_code != 200:
                console.print(f"[#ef4444]实测失败 (HTTP {rp.status_code})[/]")
                return
            pdata = rp.json() or {}
            probe_info = pdata.get("probe") or {}
            if probe_info.get("skipped"):
                console.print(f"[#eab308]网页 @ 探测跳过 ({probe_info.get('reason')})，已更新本机与隧道检查结果。[/]")
            sub = "status"
        except Exception as exc:
            console.print(f"[#ef4444]实测异常: {exc}[/]")
            return

    if sub == "mode":
        valid = {
            "smart": "自动按需（未热连/新会话/交接后自动挂一次，热连后免刷屏，断连自动补挂）",
            "manual": "严格手动（不打 /mcp 绝对不挂；显式打 /mcp 时自动保护本次任务不断连）",
            "first_turn": "仅新会话首轮",
            "always": "每轮都挂载",
        }
        if not sub_arg:
            cur_mode = "unknown"
            if client is not None and base_url:
                try:
                    rm = client.get(f"{base_url}/api/mcp/status", timeout=2.0)
                    if rm.status_code == 200:
                        cur_mode = str(((rm.json() or {}).get("mcp") or {}).get("mode") or "unknown")
                except Exception:
                    pass
            console.print(f"[bold #60a5fa]当前 MCP 挂载模式:[/] [bold #22c55e]{cur_mode}[/]  [#94a3b8]· 可选: smart | manual | first_turn | always[/]")
            return
        if sub_arg not in valid:
            console.print("[#eab308]用法: /mcp mode <smart|manual|first_turn|always>[/]")
            return
        if client is None or not base_url:
            console.print("[#ef4444]桥接客户端未就绪，无法更新 MCP 模式。[/]")
            return
        try:
            rcfg = client.post(f"{base_url}/api/config", json={"mcp_prefix": {"mode": sub_arg}}, timeout=6.0)
            if rcfg.status_code == 200:
                console.print(f"[#22c55e]✓ 已切换 MCP 挂载模式为 [bold]{sub_arg}[/]：{valid[sub_arg]}[/]")
            else:
                console.print(f"[#ef4444]切换失败 (HTTP {rcfg.status_code})[/]")
        except Exception as exc:
            console.print(f"[#ef4444]切换失败: {exc}[/]")
        return
    if sub in {"restart", "start"}:
        if not start_ps1.exists():
            console.print(f"[#ef4444]未找到 {start_ps1}[/]")
            return
        console.print(f"[#60a5fa]正在后台重启单机 LSM + 隧道（工作区: {cwd}）...[/]")
        try:
            proc = _run_ps1_quiet(
                [
                    "powershell",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(start_ps1),
                    "-Root",
                    str(cwd),
                    "-Compact",
                ],
                timeout_s=60,
            )
        except Exception as exc:
            console.print(f"[#ef4444]LSM/隧道启动异常: {exc}[/]")
            return
        if proc.returncode != 0:
            tail = _safe_error_tail(proc)
            console.print("[#ef4444]LSM/隧道启动失败，请查看 D:\\LSM-Standalone\\logs\\cloudflared.err.log[/]")
            if tail:
                console.print(f"[#94a3b8]{tail}[/]")
            return
        console.print("[#22c55e]✓ 单机 LSM + 隧道已完成重启。[/]")
        sub = "status"

    if sub == "stop":
        if stop_ps1.exists():
            try:
                _run_ps1_quiet(
                    ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(stop_ps1)],
                    timeout_s=30,
                )
            except Exception as exc:
                console.print(f"[#eab308]停止单机 LSM 时出现异常: {exc}[/]")
                return
        console.print("[#22c55e]已停止单机 LSM 与隧道。[/]")
        return

    sess = None
    if sess_path.exists():
        try:
            sess = json.loads(sess_path.read_text(encoding="utf-8"))
        except Exception:
            sess = None

    if sub == "url":
        url = str((sess or {}).get("mcp_url") or "")
        if not url:
            console.print("[#eab308]当前未检测到运行中的 LSM 会话，可输入 /lsm start 启动。[/]")
            return
        ok = copy_to_clipboard(url)
        console.print(f"[#22c55e]{'已复制到剪贴板' if ok else 'MCP URL'}:[/] [bold #7dd3fc]{url}[/]")
        return

    if sub == "token":
        if not tok_path.exists():
            console.print("[#eab308]未找到当前会话 Bearer Token 文件，可先输入 /lsm start 启动。[/]")
            return
        tok = tok_path.read_text(encoding="utf-8").strip()
        if tok and copy_to_clipboard(tok):
            console.print("[#22c55e]已将当前会话 Bearer Token 复制到剪贴板（零明文回显）。[/]")
        else:
            console.print("[#ef4444]复制 Bearer Token 失败。[/]")
        return

    if sub == "pin":
        if not sec_path.exists():
            console.print("[#eab308]未找到 D:\\LSM-Standalone\\secrets.json。[/]")
            return
        try:
            pin = str(json.loads(sec_path.read_text(encoding="utf-8")).get("oauth_admin_pin") or "").strip()
        except Exception:
            pin = ""
        if pin and copy_to_clipboard(pin):
            console.print("[#22c55e]已将 OAuth Admin PIN 复制到剪贴板（零明文回显）。[/]")
        else:
            console.print("[#ef4444]复制 OAuth Admin PIN 失败。[/]")
        return

    if not sess:
        console.print("[#eab308]当前未运行单机 LSM。[/] [#94a3b8]输入 /lsm start 可在当前工作区启动 LSM + 隧道。[/]")
        return
    provider = str(sess.get("tunnel_provider") or ("cloudflare" if sess.get("cloudflared_pid") else "local"))
    provider_label = (
        "Tailscale Funnel (永久固定域名)"
        if provider == "tailscale"
        else ("Cloudflare Quick Tunnel (临时域名)" if provider == "cloudflare" else provider)
    )
    tunnel_pid_str = f", Tunnel PID {sess.get('cloudflared_pid')}" if sess.get("cloudflared_pid") else ""
    live_line = ""
    if client is not None and base_url:
        try:
            rm = client.get(f"{base_url}/api/mcp/status", params={"force": "true", "cwd": str(cwd)}, timeout=3.0)
            if rm.status_code == 200:
                m = (rm.json() or {}).get("mcp") or {}
                sw_txt = "[bold #22c55e]已开启[/]" if m.get("enabled", True) else "[bold #94a3b8]已关闭[/]"
                web_st = str(m.get("web_chip_state") or "unknown")
                st_map = {
                    "disabled": "[bold #94a3b8]● 已关闭 (/mcp on 开启)[/]",
                    "warm": "[bold #22c55e]● 可用（已热连，本会话可直接调工具）[/]",
                    "cold": (
                        "[bold #38bdf8]● 就绪（三段均已验真，首轮或 /mcp 即挂载）[/]"
                        if web_st == "present"
                        else "[bold #eab308]● 未检测（建议运行 /mcp check 实测网页 @ 列表）[/]"
                    ),
                    "web_missing": "[bold #ef4444]● 网页缺失（Gemini 网页 @ 列表里未找到 Local Shell Mcp，请到网页重新添加/启用）[/]",
                    "auth_expired": "[bold #ef4444]● 需重授权（POST /mcp 401，请到网页重授一次权，PIN 用 /mcp pin 复制）[/]",
                    "offline": "[bold #ef4444]● 离线（本机或公网隧道不可达，请执行 /mcp restart）[/]",
                }
                st_txt = st_map.get(str(m.get("state") or ""), str(m.get("state") or "unknown"))
                idle_txt = f" · 空闲 {m['idle_s']}s" if isinstance(m.get("idle_s"), int) else ""
                checks = m.get("checks") or {}
                def _fmt_chk(k: str) -> str:
                    c = checks.get(k) or {}
                    c_st = str(c.get("state") or "unknown")
                    tag = "[#22c55e]✓[/]" if c.get("ok") else ("[#eab308]○[/]" if c_st in {"unknown", "mismatch"} else "[#ef4444]✗[/]")
                    return f"{tag} {c.get('detail') or c_st}"
                live_line = (
                    f"[bold #60a5fa]Switch   :[/] {sw_txt}  ·  [bold #60a5fa]Mode:[/] {m.get('mode', '?')}\n"
                    f"[bold #60a5fa]Status   :[/] {st_txt}{idle_txt}\n"
                    f"[bold #60a5fa]① 本机   :[/] {_fmt_chk('local')}\n"
                    f"[bold #60a5fa]② 隧道   :[/] {_fmt_chk('tunnel_auth')}\n"
                    f"[bold #60a5fa]③ 网页 @ :[/] {_fmt_chk('web_chip')}\n"
                )
        except Exception:
            pass
    console.print(
        Panel(
            f"{live_line}"
            f"[bold #60a5fa]Workspace:[/] {sess.get('workspace_root')}\n"
            f"[bold #60a5fa]Tunnel   :[/] {provider_label}\n"
            f"[bold #60a5fa]MCP URL  :[/] [bold #7dd3fc]{sess.get('mcp_url')}[/]\n"
            f"[bold #60a5fa]Local    :[/] {sess.get('local_url')} (PID {sess.get('lsm_pid')}{tunnel_pid_str})\n"
            f"[#94a3b8]快捷命令: /mcp on|off · /mcp check (实测网页@) · /mcp mode smart|manual · /mcp restart · /mcp pin[/]",
            title="[bold #22c55e]Local Shell MCP 实时状态[/]",
            border_style="#334155",
        )
    )


def is_safe_lsm_workspace(target: Path) -> bool:
    """Mirror Start-Solo-MCP.ps1 guardrails before persisting to D:\\LSM-Standalone\\last-workspace.json."""
    norm = str(target.resolve()).rstrip("\\/").lower()
    if len(norm) <= 2 or (len(norm) == 3 and norm.endswith(":\\")):
        return False
    allowed_static = r"d:\documents\gemini-web-bridge-cli\bridge\static"
    if norm == allowed_static or norm.startswith(allowed_static + "\\"):
        return True
    blocked_exact_or_parent = [
        r"c:\windows",
        r"c:\program files",
        r"c:\program files (x86)",
        r"c:\programdata",
        r"c:\users",
        os.environ.get("USERPROFILE", "").rstrip("\\/").lower(),
        os.environ.get("APPDATA", "").rstrip("\\/").lower(),
        os.environ.get("LOCALAPPDATA", "").rstrip("\\/").lower(),
        r"d:\documents",
        r"d:\documents\agent-console",
        r"d:\documents\deepseek-harness\default-workspace\claude-mesh",
        r"d:\documents\gemini-web-bridge-cli",
        r"d:\lsm-standalone",
    ]
    for b in blocked_exact_or_parent:
        if not b:
            continue
        if norm == b or norm.startswith(b + "\\") or b.startswith(norm + "\\"):
            if b in {r"d:\documents", os.environ.get("USERPROFILE", "").rstrip("\\/").lower()} and norm != b and norm.startswith(b + "\\"):
                continue
            return False
    blocked_segs = {"claude-mesh", "codex-home", "agentteams-lab", "agent-console", ".ssh", ".gnupg", ".aws", ".gemini"}
    for seg in norm.split("\\"):
        if seg in blocked_segs:
            return False
    return True


def handle_cd_command(router: Any, arg: str, console: Console) -> None:
    if not arg:
        print_workspace(router.cwd, console)
        console.print("[#94a3b8]用法 / Usage: /cd <目录路径>（支持拖入文件夹，切换后可用 @repo / @dir:<子目录> / @file:<相对路径> / @git / /review）[/]")
        return
    cleaned = arg.strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in {"'", '"'}:
        cleaned = cleaned[1:-1].strip()
    expanded = expanduser(cleaned)
    cand = Path(expanded)
    target = cand if cand.is_absolute() else (router.cwd / cand)
    try:
        target = target.resolve()
    except Exception as exc:
        console.print(f"[#ef4444]Invalid path: {exc}[/]")
        return
    if not target.exists() or not target.is_dir():
        console.print(f"[#eab308]Directory not found: {target}[/]")
        return
    router.cwd = target
    try:
        os.chdir(str(router.cwd))
    except OSError:
        pass
    is_resumed = bool(getattr(router, "_session_resumed", False))
    if not is_resumed:
        router.reset_session_memory_flag()
    router.reload_custom_commands()
    print_workspace(router.cwd, console)
    if is_resumed:
        console.print("[#94a3b8]（当前正在续接历史会话，已自动跳过新目录 AGENTS.md 注入以防串项目；如需新项目上下文请先 /clear）[/]")

    lsm_root_dir = get_lsm_standalone_root() or Path(r"D:\LSM-Standalone")
    last_ws_file = lsm_root_dir / "last-workspace.json"
    running_lsm_root = ""
    sess_file = lsm_root_dir / "runtime" / "session.json"
    if sess_file.is_file():
        try:
            running_lsm_root = str((json.loads(sess_file.read_text(encoding="utf-8")) or {}).get("workspace_root") or "").strip()
        except Exception:
            running_lsm_root = ""
    if last_ws_file.parent.exists():
        if is_safe_lsm_workspace(target):
            try:
                last_ws_file.write_text(
                    json.dumps(
                        {
                            "workspace_root": str(target),
                            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                    + "\n",
                    encoding="utf-8",
                )
                if running_lsm_root and str(Path(running_lsm_root).resolve()).rstrip("\\/").lower() != str(target).rstrip("\\/").lower():
                    console.print(
                        f"[#22c55e]已切换工作区并记住为下次默认目录。[/]\n"
                        f"[bold #eab308]⚠ 工作区未同步：[/][#94a3b8]LSM 当前仍绑定在 `{running_lsm_root}`，发 `/mcp` 前请先执行 `/mcp restart` 切根（固定域名不变）。[/]"
                    )
                else:
                    console.print("[#22c55e]已切换工作区并记住为下次默认目录。[/] [#94a3b8]（如需把 Local Shell Mcp 权限根切到该目录，输入 /mcp restart 即可，固定域名不变）[/]")
            except Exception as exc:
                console.print(f"[#22c55e]已切换工作区。[/] [#eab308]（写入默认目录失败: {exc}）[/]")
        else:
            console.print(
                "[#22c55e]已切换只读分析工作区[/] [#94a3b8]（可用 @repo / @dir: / @file: / @git / /review；该目录含受保护凭据/配置，未写入 LSM 默认可写工作区，发 /mcp 将被自动拦停防读错目录）[/]"
            )
    else:
        console.print("[#22c55e]已切换工作区。现在可直接用 @repo / @dir:<子目录> / @file:<相对路径> / @git / /review 对该项目做只读长上下文分析。[/]")
