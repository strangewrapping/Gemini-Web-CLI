"""Live Local Shell MCP 3-segment health monitor, master switch, web @-probe, and preflight gate."""

from __future__ import annotations

import ctypes
import json
import os
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from bridge.constants import get_lsm_standalone_root

from .config_helpers import _extract_conv_id

DEFAULT_IDLE_TTL_S = 3600.0  # 60 minutes (paired with LSM 4h idle timeout)
_HEALTH_CACHE_TTL_S = 4.0
_TUNNEL_CACHE_TTL_S = 20.0
_ACTIVE_2XX_WINDOW_S = 90.0  # Recent real POST /mcp 2xx confirms live tunnel & active MCP usage

_DISCONNECT_REPLY_RE = re.compile(
    r"(?:(?:local\s*shell\s*mcp|mcp\s*(?:会话|连接|服务|session))"
    r"[\s\S]{0,180}"
    r"(?:断开|断连|终止|401|unauthorized|未就绪|未连接|没有连接|没连接|未接入|没有接入|没接入|没有连上|没连上|未连上|未挂载|没有挂载|工具列表.{0,18}(?:没有|看不到|找不到|为空)|已失效|过期|不可用|disconnected|terminated|expired|session\s*(?:closed|not\s*found))"
    r"|(?:未挂载|没有挂载|未接入|没有接入|未连接|没有连接|未启用|无法调用|工具列表.{0,18}(?:没有|看不到|找不到))[\s\S]{0,80}(?:local\s*shell\s*mcp|\bmcp\b|终端工具|本地\s*shell|本机文件系统))",
    re.IGNORECASE,
)
_AUTH_ERROR_REPLY_RE = re.compile(
    r"(?:local\s*shell\s*mcp|mcp\s*(?:会话|连接|服务|session))"
    r"[\s\S]{0,160}"
    r"(?:401|unauthorized|鉴权|未授权|授权失效|重新授权|re-?auth)",
    re.IGNORECASE,
)
# Only count POST /mcp for OAuth 401 detection so public crawler GET /mcp probes cannot false-alarm.
_MCP_HTTP_LINE_RE = re.compile(r'"POST\s+/mcp(?:\?[^"]*)?\s+HTTP/[0-9.]+"\s+(\d{3})\b')


def _lsm_root() -> Optional[Path]:
    return get_lsm_standalone_root(respect_pytest=True)


def is_mcp_enabled(state: Any) -> bool:
    mcp_cfg = state.resolve_prefix_settings() if hasattr(state, "resolve_prefix_settings") else ((getattr(state, "config", None) or {}).get("mcp_prefix") or {})
    if not isinstance(mcp_cfg, dict):
        return True
    if "enabled" in mcp_cfg:
        return bool(mcp_cfg["enabled"])
    return True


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
            "last_mcp_2xx_ts": 0.0,
            "health_cache_ts": 0.0,
            "health_cache_url": "",
            "health_cache_ok": False,
            "health_fail_streak": 0,
            "tunnel_cache_ts": 0.0,
            "tunnel_cache_url": "",
            "tunnel_cache_ok": None,
            "log_mtime": 0.0,
            "out_log_mtime": 0.0,
            "web_chip_state": "unknown",
            "web_chip_checked_at": 0.0,
            "web_chip_detail": "",
            "web_chip_options": [],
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
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for attempt in range(2):
        try:
            req = urllib.request.Request(url, method="GET", headers={"Connection": "close"})
            with opener.open(req, timeout=1.2) as resp:
                ok = int(getattr(resp, "status", 200)) == 200
            if ok:
                break
        except Exception:
            ok = False
        if attempt == 0:
            time.sleep(0.12)
    prev_ok = bool(tr.get("health_cache_ok")) and tr.get("health_cache_url") == url
    if ok:
        tr["health_fail_streak"] = 0
    else:
        tr["health_fail_streak"] = int(tr.get("health_fail_streak") or 0) + 1
        if not force and prev_ok and tr["health_fail_streak"] < 2:
            tr["health_cache_ts"] = now
            return True
    tr["health_cache_ts"] = now
    tr["health_cache_url"] = url
    tr["health_cache_ok"] = ok
    return ok


def _public_ssl_context() -> ssl.SSLContext:
    """Build strict TLS context preferring certifi's updated CA bundle (avoids stale OS cross-sign paths)."""
    try:
        import certifi
        cafile = certifi.where()
        if cafile:
            return ssl.create_default_context(cafile=cafile)
    except Exception:
        pass
    return ssl.create_default_context()


def _probe_public_tunnel(mcp_url: str, tr: Dict[str, Any], *, force: bool = False) -> Optional[bool]:
    """Check whether the public https tunnel endpoint is reachable (<500) without touching /mcp auth."""
    raw = str(mcp_url or "").strip()
    if not raw.lower().startswith("https://"):
        return None
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return None
    try:
        parsed = urllib.parse.urlsplit(raw)
        probe_url = f"{parsed.scheme}://{parsed.netloc}/healthz"
    except Exception:
        return None
    now = time.monotonic()
    if not force and tr.get("tunnel_cache_url") == probe_url and (now - float(tr.get("tunnel_cache_ts") or 0.0)) < _TUNNEL_CACHE_TTL_S:
        return tr.get("tunnel_cache_ok")
    ctx = _public_ssl_context()
    req = urllib.request.Request(probe_url, method="GET", headers={"User-Agent": "GeminiWebBridge-Health/1.0"})
    ok = False
    openers = (
        (urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=ctx)), 1.5),
        (urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx)), 2.0),
    )
    for opener, t_out in openers:
        try:
            with opener.open(req, timeout=t_out) as resp:
                ok = int(getattr(resp, "status", 200)) < 500
            break
        except urllib.error.HTTPError as he:
            ok = int(getattr(he, "code", 500)) < 500
            break
        except Exception:
            ok = False
    tr["tunnel_cache_ts"] = now
    tr["tunnel_cache_url"] = probe_url
    tr["tunnel_cache_ok"] = ok
    return ok


def count_lsm_tool_calls() -> int:
    """Count tool calls via lsm.err.log CallToolRequest and unbuffered lsm.out.log POST /mcp 200."""
    root = _lsm_root()
    if root is None:
        return 0
    err_calls = 0
    log_path = root / "logs" / "lsm.err.log"
    try:
        if log_path.is_file():
            err_calls = log_path.read_bytes().count(b"CallToolRequest")
    except OSError:
        err_calls = 0
    out_calls = 0
    out_path = root / "logs" / "lsm.out.log"
    try:
        if out_path.is_file():
            raw_out = out_path.read_bytes()
            post_200 = raw_out.count(b'"POST /mcp HTTP/1.1" 200')
            # Subtract up to 2 handshake calls (initialize + tools/list)
            out_calls = max(0, post_200 - 2)
    except OSError:
        out_calls = 0
    return max(err_calls, out_calls)


def _refresh_from_lsm_log(root: Path, pid: int, tr: Dict[str, Any]) -> None:
    """Refresh idle timestamp ONLY for an already-bound warm conversation (never fake-warm new chats)."""
    if int(tr.get("warm_pid") or 0) != pid or not str(tr.get("warm_conv_id") or "").strip():
        return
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
            fh.seek(max(0, st.st_size - 2048))
            tail = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return
    if "CallToolRequest" in tail or "ListToolsRequest" in tail:
        obs_ts = time.monotonic() - max(0.0, time.time() - st.st_mtime)
        if obs_ts > float(tr.get("last_warm_ts") or 0.0):
            tr["last_warm_ts"] = obs_ts


def _refresh_from_lsm_access_log(root: Path, tr: Dict[str, Any]) -> None:
    """Inspect lsm.out.log tail strictly for positive POST /mcp 2xx proof (never false-alarm on OAuth 401 handshakes)."""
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
            fh.seek(max(0, st.st_size - 8192))
            tail = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return
    seen_2xx = False
    for ln in tail.splitlines():
        m = _MCP_HTTP_LINE_RE.search(ln)
        if m:
            code = int(m.group(1))
            if 200 <= code < 300:
                seen_2xx = True
    if seen_2xx:
        age = max(0.0, time.time() - st.st_mtime)
        obs_ts = time.monotonic() - age
        tr["last_mcp_2xx_ts"] = max(float(tr.get("last_mcp_2xx_ts") or 0.0), obs_ts)
        if obs_ts >= float(tr.get("auth_failed_ts") or 0.0):
            tr["auth_failed_ts"] = 0.0
        if obs_ts >= float(tr.get("last_disconnect_ts") or 0.0):
            tr["last_disconnect_ts"] = 0.0
            tr["last_disconnect_reason"] = ""


def record_web_mcp_probe(
    state: Any,
    *,
    available: bool,
    detail: str = "",
    options: Optional[List[str]] = None,
) -> None:
    tr = _tracker(state)
    tr["web_chip_state"] = "present" if available else "missing"
    tr["web_chip_checked_at"] = time.time()
    tr["web_chip_detail"] = str(detail or "").strip()
    if options is not None:
        tr["web_chip_options"] = [str(x) for x in options if str(x).strip()][:12]
    if not available:
        tr["warm_conv_id"] = ""


def clear_web_mcp_probe(state: Any) -> None:
    tr = _tracker(state)
    tr["web_chip_state"] = "unknown"
    tr["web_chip_checked_at"] = 0.0
    tr["web_chip_detail"] = ""
    tr["web_chip_options"] = []


async def probe_mcp_web_chip(state: Any, ext: Any, *, timeout_s: float = 6.0) -> Dict[str, Any]:
    """Actively probe Gemini Web's @-mention popover via extension without sending a message."""
    if ext is None:
        return {"ok": False, "skipped": True, "reason": "extension_offline"}
    mcp_cfg = state.resolve_prefix_settings() if hasattr(state, "resolve_prefix_settings") else {}
    app_name = str(mcp_cfg.get("app_name") or "Local Shell Mcp")
    chip_query = str(mcp_cfg.get("chip_query") or "Local")
    try:
        resp = await state.send_ext_request(
            ext,
            {"type": "PROBE_MCP_CHIP", "appName": app_name, "chipQuery": chip_query, "waitMs": 1400},
            timeout_s=timeout_s,
        )
    except Exception as exc:
        return {"ok": False, "skipped": True, "reason": str(exc)}
    if isinstance(resp, dict) and resp.get("ok") and not resp.get("skipped"):
        avail = bool(resp.get("available"))
        opts = resp.get("visibleOptions") if isinstance(resp.get("visibleOptions"), list) else []
        detail = str(resp.get("matchedLabel") or "") if avail else f"未在网页 @ 列表中找到 {app_name}"
        record_web_mcp_probe(state, available=avail, detail=detail, options=opts)
    return resp if isinstance(resp, dict) else {"ok": False, "reason": "invalid_response"}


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
    if tr.get("web_chip_state") != "present":
        tr["web_chip_state"] = "present"
        tr["web_chip_checked_at"] = time.time()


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


def _norm_ws_path(raw: str) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    try:
        s = str(Path(s).resolve())
    except Exception:
        pass
    return s.rstrip("\\/").lower()


def get_mcp_link_status(
    state: Any,
    *,
    probe_http: bool = True,
    force_probe: bool = False,
    cli_cwd: str = "",
) -> Dict[str, Any]:
    mcp_cfg = state.resolve_prefix_settings() if hasattr(state, "resolve_prefix_settings") else (state.config.get("mcp_prefix") or {})
    enabled = is_mcp_enabled(state)
    mode = str(mcp_cfg.get("mode") or "smart").strip().lower()
    app_name = str(mcp_cfg.get("app_name") or "Local Shell Mcp")
    idle_ttl_s = float(mcp_cfg.get("smart_idle_ttl_s") or DEFAULT_IDLE_TTL_S)
    tr = _tracker(state)
    web_chip_state = str(tr.get("web_chip_state") or "unknown")
    web_chip_checked_at = float(tr.get("web_chip_checked_at") or 0.0)
    web_chip_detail = str(tr.get("web_chip_detail") or "")
    web_chip_options = list(tr.get("web_chip_options") or [])

    base_out: Dict[str, Any] = {
        "configured": False,
        "enabled": enabled,
        "state": "disabled" if not enabled else "none",
        "reason": "disabled_by_user" if not enabled else "no_session",
        "provider": "",
        "pid": None,
        "local_url": "",
        "mcp_url": "",
        "workspace_root": "",
        "workspace_mismatch": False,
        "idle_s": None,
        "mode": mode,
        "app_name": app_name,
        "web_chip_state": web_chip_state,
        "web_chip_checked_at": web_chip_checked_at,
        "web_chip_detail": web_chip_detail,
        "web_chip_options": web_chip_options,
        "checks": {
            "local": {"ok": False, "state": "none", "detail": "未检测到单机 LSM 会话"},
            "tunnel_auth": {"ok": False, "state": "none", "detail": "未配置公网隧道"},
            "web_chip": {
                "ok": web_chip_state == "present",
                "state": web_chip_state,
                "detail": web_chip_detail or ("已确认存在" if web_chip_state == "present" else ("未在网页 @ 列表中找到" if web_chip_state == "missing" else "尚未在网页实测 @ 列表")),
                "checked_at": web_chip_checked_at,
            },
        },
    }

    root = _lsm_root()
    sess = None
    if root is not None:
        sess_path = root / "runtime" / "session.json"
        if sess_path.is_file():
            try:
                parsed = json.loads(sess_path.read_text(encoding="utf-8"))
                if isinstance(parsed, dict):
                    sess = parsed
            except Exception:
                sess = None

    if not sess:
        return base_out

    pid = int(sess.get("lsm_pid") or 0)
    local_url = str(sess.get("local_url") or "").strip()
    mcp_url = str(sess.get("mcp_url") or "").strip()
    ws_root = str(sess.get("workspace_root") or "")
    provider = str(sess.get("tunnel_provider") or ("cloudflare" if sess.get("cloudflared_pid") else "local")).strip().lower()
    ws_mismatch = bool(cli_cwd and ws_root and _norm_ws_path(cli_cwd) != _norm_ws_path(ws_root))

    base_out.update({
        "configured": True,
        "provider": provider,
        "pid": pid or None,
        "local_url": local_url,
        "mcp_url": mcp_url,
        "workspace_root": ws_root,
        "workspace_mismatch": ws_mismatch,
    })

    pid_alive = (pid <= 0) or _is_pid_alive(pid)
    healthz_ok = True if (not probe_http or not local_url) else _probe_healthz(local_url, tr, force=force_probe)
    local_ok = bool(pid_alive and healthz_ok)
    if not pid_alive:
        base_out["checks"]["local"] = {"ok": False, "state": "offline", "detail": f"LSM 进程已退出 (PID {pid})"}
    elif not healthz_ok:
        base_out["checks"]["local"] = {"ok": False, "state": "offline", "detail": "本机 /healthz 未响应"}
    elif ws_mismatch:
        base_out["checks"]["local"] = {"ok": False, "state": "mismatch", "detail": f"目录错位 (LSM={ws_root})"}
    else:
        base_out["checks"]["local"] = {"ok": True, "state": "ok", "detail": ws_root or local_url}

    if local_ok and root is not None:
        if pid > 0:
            _refresh_from_lsm_log(root, pid, tr)
        _refresh_from_lsm_access_log(root, tr)

    now_m = time.monotonic()
    turn_lock = getattr(state, "turn_lock", None)
    turn_busy = bool(turn_lock is not None and callable(getattr(turn_lock, "locked", None)) and turn_lock.locked())
    tunnel_ok = _probe_public_tunnel(mcp_url, tr, force=force_probe) if (probe_http and local_ok and mcp_url) else tr.get("tunnel_cache_ok")
    last_warm = float(tr.get("last_warm_ts") or 0.0)
    last_disc = float(tr.get("last_disconnect_ts") or 0.0)
    auth_fail = float(tr.get("auth_failed_ts") or 0.0)
    last_2xx = float(tr.get("last_mcp_2xx_ts") or 0.0)
    warm_pid = int(tr.get("warm_pid") or 0)
    recent_tunnel_2xx = bool(local_ok and last_2xx > 0.0 and (now_m - last_2xx) <= _ACTIVE_2XX_WINDOW_S)
    # Only explicit Gemini 401 failures set auth_expired, and NEVER during an active turn or after a fresher 2xx
    auth_expired = bool(not turn_busy and auth_fail > max(last_warm, last_2xx, 0.0))
    tunnel_effective_ok = True if (tunnel_ok is False and not force_probe and recent_tunnel_2xx) else tunnel_ok

    if not local_ok:
        base_out["checks"]["tunnel_auth"] = {"ok": False, "state": "offline", "detail": "本机服务离线"}
    elif tunnel_effective_ok is False:
        base_out["checks"]["tunnel_auth"] = {"ok": False, "state": "offline", "detail": "公网隧道不可达"}
    elif auth_expired:
        base_out["checks"]["tunnel_auth"] = {"ok": False, "state": "auth_expired", "detail": "网页端报告 401 鉴权失效，需在网页重新授权"}
    else:
        tun_lbl = "Tailscale 固定域名" if provider == "tailscale" else ("Cloudflare 隧道" if provider == "cloudflare" else "本地通道")
        base_out["checks"]["tunnel_auth"] = {"ok": True, "state": "ok", "detail": f"{tun_lbl}正常"}

    if not enabled:
        base_out.update({"state": "disabled", "reason": "disabled_by_user"})
        return base_out
    if not pid_alive:
        base_out.update({"state": "offline", "reason": "pid_dead"})
        return base_out
    if not healthz_ok:
        base_out.update({"state": "offline", "reason": "healthz_failed"})
        return base_out
    if tunnel_effective_ok is False:
        base_out.update({"state": "offline", "reason": "tunnel_unreachable"})
        return base_out
    if auth_expired:
        base_out.update({"state": "auth_expired", "reason": "oauth_401"})
        return base_out
    if web_chip_state == "missing":
        base_out.update({"state": "web_missing", "reason": "web_chip_missing"})
        return base_out
    if turn_busy and recent_tunnel_2xx:
        base_out["idle_s"] = max(0, int(now_m - last_2xx))
        base_out.update({"state": "warm", "reason": "active_mcp_2xx"})
        return base_out

    now = now_m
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
    if not is_mcp_enabled(state):
        return False, "disabled"
    perm = str((state.config or {}).get("permission_mode") or "ask").strip().lower()
    if perm == "readonly":
        return False, "readonly"
    st = get_mcp_link_status(state, probe_http=True)
    if st["state"] == "cold":
        return True, str(st.get("reason") or "session_cold")
    return False, str(st.get("state") or "none")


def evaluate_mcp_preflight(
    state: Any,
    *,
    cli_cwd: str = "",
    explicit_mcp: bool = False,
    directive_cmd: Optional[str] = None,
) -> Dict[str, Any]:
    """Unified pre-send MCP right-of-way gate (red-light stops before wasting a Gemini turn)."""
    st = get_mcp_link_status(state, probe_http=True, cli_cwd=cli_cwd)
    lsm_state = str(st.get("state") or "none")
    if lsm_state == "disabled":
        if explicit_mcp:
            return {
                "action": "block",
                "code": "mcp_disabled",
                "message": (
                    "**MCP 总开关当前已关闭（已拦停 `/mcp`，未消耗额度）**\n\n"
                    "- 请先运行 `/mcp on` 或在 `/ui` 伴生窗打开 **MCP 开关** 后再使用 `/mcp`。\n"
                    "- 若只想纯聊天不调本地工具，去掉 `/mcp` 前缀直接发即可。"
                ),
                "status": st,
            }
        return {"action": "allow", "code": "", "message": "", "status": st}

    if lsm_state == "none":
        return {"action": "allow", "code": "", "message": "", "status": st}

    perm = str((state.config or {}).get("permission_mode") or "ask").strip().lower()
    mode = str(st.get("mode") or "smart").strip().lower()
    cmd = str(directive_cmd or "").strip().lower()
    wants_mcp = bool(explicit_mcp or (mode in {"smart", "always"} and perm != "readonly" and cmd not in {"raw", "web"}))

    if explicit_mcp and lsm_state == "offline":
        detail = str(((st.get("checks") or {}).get("tunnel_auth") or {}).get("detail") or ((st.get("checks") or {}).get("local") or {}).get("detail") or "")
        return {
            "action": "block",
            "code": "mcp_offline",
            "message": (
                f"**Local Shell Mcp 当前离线（已拦停本次发送，未消耗额度）**\n\n"
                f"- 检测结果：{detail or st.get('reason')}\n"
                "- 请先运行 `/mcp start`（或 `/mcp restart`）启动本机服务与隧道后再重试。\n"
                "- 若只想纯聊天不调本地工具，去掉 `/mcp` 前缀（或关闭 `/mcp off`）即可直接发。"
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
                "3. 授权完成后直接重发本轮即可（若只想纯聊天跳过 MCP，可用 `/raw <内容>` 或 `/mcp off`）。"
            ),
            "status": st,
        }

    if wants_mcp and lsm_state == "web_missing":
        app_name = str(st.get("app_name") or "Local Shell Mcp")
        return {
            "action": "block",
            "code": "mcp_web_missing",
            "message": (
                f"**Gemini 网页 `@` 列表中未找到 `{app_name}` — 已在本地拦停，未消耗额度**\n\n"
                "1. 运行 `/browser show` 打开 Gemini 网页，检查扩展/工具中是否已添加并启用该 MCP；\n"
                "2. 确认网页输入 `@` 能看到它后，运行 `/mcp check`（或在 `/ui` 点「立即实测」）刷新状态；\n"
                "3. 若只想纯聊天不调工具，可用 `/raw <内容>` 或 `/mcp off`。"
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
                    "- 请先运行 `/mcp restart`（或在 `/ui` 点「重启对齐目录」）后再发。"
                ),
                "status": st,
            }

    return {"action": "allow", "code": "", "message": "", "status": st}
