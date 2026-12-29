"""Live Local Shell MCP health monitor, smart on-demand prefix decision, and disconnect detector."""

from __future__ import annotations

import ctypes
import json
import os
import re
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from .config_helpers import _extract_conv_id

DEFAULT_IDLE_TTL_S = 3600.0  # 60 minutes (paired with LSM 4h idle timeout)
_HEALTH_CACHE_TTL_S = 4.0

_DISCONNECT_REPLY_RE = re.compile(
    r"(?:(?:local\s*shell\s*mcp|mcp\s*(?:会话|连接|服务|session))"
    r"[\s\S]{0,180}"
    r"(?:断开|断连|终止|401|unauthorized|未就绪|未连接|没有连上|没连上|未连上|未挂载|没有挂载|工具列表.{0,12}没有|已失效|过期|不可用|disconnected|terminated|expired|session\s*(?:closed|not\s*found))"
    r"|(?:未挂载|没有挂载|未连接|没有连接|未启用|无法调用)[\s\S]{0,80}(?:local\s*shell\s*mcp|\bmcp\b|终端工具|本机文件系统))",
    re.IGNORECASE,
)
_AUTH_ERROR_REPLY_RE = re.compile(
    r"(?:local\s*shell\s*mcp|mcp\s*(?:会话|连接|服务|session))"
    r"[\s\S]{0,160}"
    r"(?:401|unauthorized|鉴权|未授权|授权失效|重新授权|re-?auth)",
    re.IGNORECASE,
)
_MCP_HTTP_LINE_RE = re.compile(r'"(?:POST|GET|DELETE)\s+/mcp(?:\?[^"]*)?\s+HTTP/[0-9.]+"\s+(\d{3})\b')


def _lsm_root() -> Optional[Path]:
    env_root = os.environ.get("LSM_STANDALONE_ROOT", "").strip()
    if env_root:
        return Path(env_root)
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return None
    return Path(r"D:\LSM-Standalone")


def _tracker(state: Any) -> Dict[str, Any]:
    tr = getattr(state, "_mcp_tracker", None)
    if not isinstance(tr, dict):
        tr = {
            "warm_pid": 0,
            "warm_conv_id": "",
            "last_warm_ts": 0.0,
            "last_disconnect_ts": 0.0,
            "last_disconnect_reason": "",
            "auth_failed_ts": 0.0,
            "health_cache_ts": 0.0,
            "health_cache_url": "",
            "health_cache_ok": False,
            "log_mtime": 0.0,
            "out_log_mtime": 0.0,
        }
        setattr(state, "_mcp_tracker", tr)
    return tr


def _current_conv_id(state: Any) -> str:
    sess = getattr(state, "session", None)
    cid = str(getattr(sess, "conv_id", "") or "").strip() if sess is not None else ""
    if cid:
        return cid
    get_ext = getattr(state, "get_active_extension", None)
    if callable(get_ext):
        try:
            ext = get_ext()
            if ext is not None and getattr(ext, "url", ""):
                return _extract_conv_id(str(ext.url))
        except Exception:
            pass
    return ""


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            h = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not h:
                return False
            try:
                code = ctypes.c_ulong(0)
                if ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code)):
                    return int(code.value) == STILL_ACTIVE
                return True
            finally:
                ctypes.windll.kernel32.CloseHandle(h)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _probe_healthz(local_url: str, tr: Dict[str, Any], *, force: bool = False) -> bool:
    url = str(local_url or "").rstrip("/") + "/healthz"
    if not url.startswith("http"):
        return False
    now = time.monotonic()
    if not force and tr["health_cache_url"] == url and (now - float(tr["health_cache_ts"])) < _HEALTH_CACHE_TTL_S:
        return bool(tr["health_cache_ok"])
    ok = False
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(url, method="GET")
        with opener.open(req, timeout=0.6) as resp:
            ok = int(getattr(resp, "status", 200)) == 200
    except Exception:
        ok = False
    tr["health_cache_ts"] = now
    tr["health_cache_url"] = url
    tr["health_cache_ok"] = ok
    return ok


def count_lsm_tool_calls() -> int:
    """Count total CallToolRequest entries in the active LSM process's lsm.err.log."""
    root = _lsm_root()
    if root is None:
        return 0
    log_path = root / "logs" / "lsm.err.log"
    try:
        if not log_path.is_file():
            return 0
        raw = log_path.read_bytes()
    except OSError:
        return 0
    return raw.count(b"CallToolRequest")


def _refresh_from_lsm_log(root: Path, pid: int, tr: Dict[str, Any]) -> None:
    log_path = root / "logs" / "lsm.err.log"
    try:
        st = log_path.stat()
    except OSError:
        return
    if st.st_mtime <= float(tr.get("log_mtime") or 0.0):
        return
    tr["log_mtime"] = st.st_mtime
    try:
        with log_path.open("rb") as fh:
            size = st.st_size
            fh.seek(max(0, size - 2048))
            tail = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return
    if "CallToolRequest" in tail or "ListToolsRequest" in tail:
        age = max(0.0, time.time() - st.st_mtime)
        obs_ts = time.monotonic() - age
        if obs_ts > float(tr.get("last_warm_ts") or 0.0):
            tr["warm_pid"] = pid
            tr["last_warm_ts"] = obs_ts


def _refresh_from_lsm_access_log(root: Path, tr: Dict[str, Any]) -> None:
    """Inspect lsm.out.log tail for recent /mcp 401 Unauthorized vs 2xx responses."""
    out_path = root / "logs" / "lsm.out.log"
    try:
        st = out_path.stat()
    except OSError:
        return
    if st.st_mtime <= float(tr.get("out_log_mtime") or 0.0):
        return
    tr["out_log_mtime"] = st.st_mtime
    try:
        with out_path.open("rb") as fh:
            size = st.st_size
            fh.seek(max(0, size - 4096))
            tail = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return
    last_code = 0
    for ln in tail.splitlines():
        m = _MCP_HTTP_LINE_RE.search(ln)
        if m:
            last_code = int(m.group(1))
    if last_code == 401:
        age = max(0.0, time.time() - st.st_mtime)
        tr["auth_failed_ts"] = max(float(tr.get("auth_failed_ts") or 0.0), time.monotonic() - age)
    elif 200 <= last_code < 300:
        tr["auth_failed_ts"] = 0.0


def mark_mcp_warm(state: Any, pid: Optional[int] = None, conv_id: Optional[str] = None) -> None:
    tr = _tracker(state)
    resolved_pid = pid
    if resolved_pid is None:
        root = _lsm_root()
        if root is not None:
            sess_p = root / "runtime" / "session.json"
            if sess_p.is_file():
                try:
                    resolved_pid = int((json.loads(sess_p.read_text(encoding="utf-8")) or {}).get("lsm_pid") or 0)
                except Exception:
                    resolved_pid = 0
    tr["warm_pid"] = int(resolved_pid or tr.get("warm_pid") or 0)
    resolved_cid = _extract_conv_id(conv_id) or (conv_id.strip() if isinstance(conv_id, str) and "/" not in conv_id else "")
    if not resolved_cid:
        resolved_cid = _current_conv_id(state)
    if resolved_cid:
        tr["warm_conv_id"] = resolved_cid
    tr["last_warm_ts"] = time.monotonic()
    tr["last_disconnect_ts"] = 0.0
    tr["last_disconnect_reason"] = ""
    tr["auth_failed_ts"] = 0.0


def mark_mcp_disconnected(state: Any, reason: str = "disconnected") -> None:
    tr = _tracker(state)
    tr["last_disconnect_ts"] = time.monotonic()
    tr["last_disconnect_reason"] = str(reason or "disconnected")


def mark_mcp_cold_for_new_chat(state: Any, reason: str = "new_conversation") -> None:
    """Clear per-conversation MCP warm binding when opening a brand-new blank chat."""
    tr = _tracker(state)
    now = time.monotonic()
    tr["warm_conv_id"] = ""
    tr["last_disconnect_ts"] = max(now, float(tr.get("last_warm_ts") or 0.0) + 0.001)
    tr["last_disconnect_reason"] = str(reason or "new_conversation")


def mark_mcp_auth_expired(state: Any) -> None:
    tr = _tracker(state)
    now = time.monotonic()
    tr["auth_failed_ts"] = now
    tr["last_disconnect_ts"] = now
    tr["last_disconnect_reason"] = "oauth_401"


def is_mcp_auth_error_reply(text: str, tool_cards: int = 0) -> bool:
    if int(tool_cards or 0) > 0:
        return False
    head = (text or "").strip()[:360]
    return bool(head and _AUTH_ERROR_REPLY_RE.search(head))


def is_mcp_disconnect_reply(text: str, tool_cards: int = 0) -> bool:
    if int(tool_cards or 0) > 0:
        return False
    head = (text or "").strip()[:360]
    if not head:
        return False
    return bool(_DISCONNECT_REPLY_RE.search(head))


def get_mcp_link_status(state: Any, *, probe_http: bool = True, force_probe: bool = False) -> Dict[str, Any]:
    mcp_cfg = state.resolve_prefix_settings() if hasattr(state, "resolve_prefix_settings") else (state.config.get("mcp_prefix") or {})
    mode = str(mcp_cfg.get("mode") or "smart").strip().lower()
    idle_ttl_s = float(mcp_cfg.get("smart_idle_ttl_s") or DEFAULT_IDLE_TTL_S)
    root = _lsm_root()
    base_out: Dict[str, Any] = {
        "configured": False,
        "state": "none",
        "reason": "no_session",
        "provider": "",
        "pid": None,
        "local_url": "",
        "mcp_url": "",
        "workspace_root": "",
        "idle_s": None,
        "mode": mode,
    }
    if root is None:
        return base_out
    sess_path = root / "runtime" / "session.json"
    if not sess_path.is_file():
        return base_out
    try:
        sess = json.loads(sess_path.read_text(encoding="utf-8"))
        if not isinstance(sess, dict):
            return base_out
    except Exception:
        return base_out

    pid = int(sess.get("lsm_pid") or 0)
    local_url = str(sess.get("local_url") or "").strip()
    mcp_url = str(sess.get("mcp_url") or "").strip()
    provider = str(sess.get("tunnel_provider") or ("cloudflare" if sess.get("cloudflared_pid") else "local")).strip().lower()
    base_out.update({
        "configured": True,
        "provider": provider,
        "pid": pid or None,
        "local_url": local_url,
        "mcp_url": mcp_url,
        "workspace_root": str(sess.get("workspace_root") or ""),
    })

    tr = _tracker(state)
    if pid > 0 and not _is_pid_alive(pid):
        base_out.update({"state": "offline", "reason": "pid_dead"})
        return base_out
    if probe_http and local_url and not _probe_healthz(local_url, tr, force=force_probe):
        base_out.update({"state": "offline", "reason": "healthz_failed"})
        return base_out

    if pid > 0:
        _refresh_from_lsm_log(root, pid, tr)
    _refresh_from_lsm_access_log(root, tr)

    now = time.monotonic()
    last_warm = float(tr.get("last_warm_ts") or 0.0)
    last_disc = float(tr.get("last_disconnect_ts") or 0.0)
    auth_fail = float(tr.get("auth_failed_ts") or 0.0)
    warm_pid = int(tr.get("warm_pid") or 0)

    if auth_fail > max(last_warm, 0.0):
        base_out.update({"state": "auth_expired", "reason": "oauth_401"})
        return base_out
    if last_disc > last_warm:
        base_out.update({"state": "cold", "reason": tr.get("last_disconnect_reason") or "after_disconnect"})
        return base_out
    if pid > 0 and warm_pid != pid:
        reason = "lsm_restarted" if warm_pid > 0 else "session_cold"
        base_out.update({"state": "cold", "reason": reason})
        return base_out
    if last_warm <= 0.0:
        base_out.update({"state": "cold", "reason": "session_cold"})
        return base_out
    warm_cid = str(tr.get("warm_conv_id") or "").strip()
    cur_cid = _current_conv_id(state)
    if warm_cid and cur_cid != warm_cid:
        base_out.update({"state": "cold", "reason": "new_conversation"})
        return base_out

    idle_s = max(0, int(now - last_warm))
    base_out["idle_s"] = idle_s
    if idle_s >= idle_ttl_s:
        base_out.update({"state": "cold", "reason": "idle_timeout"})
        return base_out

    base_out.update({"state": "warm", "reason": "warm"})
    return base_out


def should_auto_attach_mcp(state: Any) -> Tuple[bool, str]:
    perm = str((state.config or {}).get("permission_mode") or "ask").strip().lower()
    if perm == "readonly":
        return False, "readonly"
    st = get_mcp_link_status(state, probe_http=True)
    if st["state"] == "cold":
        return True, str(st.get("reason") or "session_cold")
    return False, str(st.get("state") or "none")


def _norm_ws_path(raw: str) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    try:
        s = str(Path(s).resolve())
    except Exception:
        pass
    return s.rstrip("\\/").lower()


def evaluate_mcp_preflight(
    state: Any,
    *,
    cli_cwd: str = "",
    explicit_mcp: bool = False,
    directive_cmd: Optional[str] = None,
) -> Dict[str, Any]:
    """Unified pre-send MCP right-of-way gate (red-light stops before wasting a Gemini turn)."""
    st = get_mcp_link_status(state, probe_http=True)
    lsm_state = str(st.get("state") or "none")
    if lsm_state == "none":
        return {"action": "allow", "code": "", "message": "", "status": st}

    perm = str((state.config or {}).get("permission_mode") or "ask").strip().lower()
    mode = str(st.get("mode") or "smart").strip().lower()
    cmd = str(directive_cmd or "").strip().lower()
    wants_mcp = bool(explicit_mcp or (mode == "smart" and perm != "readonly" and cmd not in {"raw", "web"}))

    if explicit_mcp and lsm_state == "offline":
        return {
            "action": "block",
            "code": "mcp_offline",
            "message": (
                "**Local Shell Mcp 当前离线（已拦停本次发送，未消耗额度）**\n\n"
                "- 请先运行 `/mcp start`（或 `/mcp restart`）启动本机 MCP 服务后再重试。\n"
                "- 若只想纯聊天不调本地工具，去掉 `/mcp` 前缀（或加 `/raw`）即可直接发。"
            ),
            "status": st,
        }

    if wants_mcp and lsm_state == "auth_expired":
        return {
            "action": "block",
            "code": "mcp_auth_expired",
            "message": (
                "**Local Shell Mcp 鉴权已失效 (401 Unauthorized) — 已在本地拦停，未消耗额度**\n\n"
                "1. 运行 `/mcp pin` 复制管理员 PIN；\n"
                "2. 运行 `/browser show` 到 Gemini 网页对 `Local Shell Mcp` 点一次**重新授权**；\n"
                "3. 授权完成后直接重发本轮即可（若只想纯聊天跳过 MCP，可用 `/raw <内容>`）。"
            ),
            "status": st,
        }

    if explicit_mcp and cli_cwd and st.get("workspace_root") and lsm_state in {"warm", "cold"}:
        n_cli = _norm_ws_path(cli_cwd)
        n_lsm = _norm_ws_path(str(st.get("workspace_root") or ""))
        if n_cli and n_lsm and n_cli != n_lsm:
            from bridge.features.lsm_workspace import is_safe_lsm_workspace

            if not is_safe_lsm_workspace(Path(cli_cwd)):
                return {
                    "action": "block",
                    "code": "mcp_protected_workspace",
                    "message": (
                        f"**当前目录受安全护栏保护（已拦停 `/mcp`，防止读错目录）**\n\n"
                        f"- 终端目录：`{cli_cwd}`（含受保护凭据/配置，禁止作为 LSM 可写根）\n"
                        f"- LSM 当前仍绑定：`{st.get('workspace_root')}`\n"
                        "- 建议：改用 `@dir:.` 做只读分析，或先 `/cd` 到具体安全子项目再运行 `/mcp restart`。"
                    ),
                    "status": st,
                }
            return {
                "action": "block",
                "code": "mcp_workspace_mismatch",
                "message": (
                    f"**工作区错位（已拦停 `/mcp`，防止跨项目误改）**\n\n"
                    f"- 终端当前目录：`{cli_cwd}`\n"
                    f"- LSM 仍绑定旧目录：`{st.get('workspace_root')}`\n"
                    "- 请先运行 `/mcp restart` 把 LSM 切到当前目录后再发（若不想调本地工具，去掉 `/mcp` 即可）。"
                ),
                "status": st,
            }

    return {"action": "allow", "code": "", "message": "", "status": st}
