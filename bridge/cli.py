"""Standalone open-source modern TUI CLI for Gemini Web Local Bridge.

Inspired by Antigravity (agy) CLI aesthetics — 100% open-source Python (rich + prompt_toolkit),
zero dependency on external agy.exe or ~/.gemini/.

Features:
  - Rainbow emblem header + active profile & workspace path
  - Live streaming Markdown rendering with syntax-highlighted code blocks & animated spinner
  - Interactive '/' slash-command autocomplete dropdown with descriptions
  - Sticky bottom status bar showing real-time Gemini Web state:
      ● 网页桥 | 网页余 XX% · 周余 YY% | 上下文 X轮/Y% | Neon·Medium · Chat
  - Persistent command history + clean non-interactive '-p' print mode
"""

from __future__ import annotations

import argparse
import atexit
import codecs
import ctypes
import io
import json
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterable, Optional, Tuple

import httpx
from pygments import highlight as pygments_highlight
from pygments.formatters import TerminalTrueColorFormatter
from pygments.lexers import TextLexer, get_lexer_by_name
from prompt_toolkit import PromptSession
from prompt_toolkit.application import run_in_terminal
from prompt_toolkit.completion import Completer, Completion
from prompt_toolkit.formatted_text import HTML
from prompt_toolkit.history import FileHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.styles import Style as PTStyle
from rich import box
from rich.cells import cell_len, get_character_cell_size
from rich.console import Console, Group
from rich.live import Live
from rich.markdown import Markdown
from rich.panel import Panel
from rich.rule import Rule
from rich.spinner import Spinner
from rich.table import Table
from rich.text import Text

PROJECT_ROOT = Path(os.environ.get("GEMINI_BRIDGE_ROOT", Path(__file__).resolve().parent.parent)).resolve()
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from bridge.features import (
    APP_VERSION,
    FeatureRouter,
    MIN_EXTENSION_VERSION,
    V11_SLASH_COMMANDS,
    expand_prompt_mentions,
    get_v11_slash_commands,
    is_extension_outdated,
    read_cached_update_status,
    start_background_update_check,
)
from bridge.i18n import available_languages, get_language, set_language, t

CONFIG_PATH = PROJECT_ROOT / "config.json"
SECRETS_PATH = PROJECT_ROOT / "secrets.json"
HISTORY_PATH = PROJECT_ROOT / "logs" / ".cli_history"

if os.name == "nt":
    os.system("")

CLI_VERSION = APP_VERSION

def get_slash_commands() -> list[Tuple[str, str]]:
    return [
        # Claude Code-style core session & context commands
        ("/clear", t("cmd.clear")),
        ("/compact", t("cmd.compact")),
        ("/context", t("cmd.context")),
        ("/resume", t("cmd.resume")),
        ("/model", t("cmd.model")),
        ("/think", t("cmd.think")),
        ("/permissions", t("cmd.permissions")),
        ("/mcp", t("cmd.mcp")),
        ("/usage", t("cmd.usage")),
        ("/status", t("cmd.status")),
        *get_v11_slash_commands(),
        # Gemini Web Bridge & TUI utilities
        ("/theme", "切换暗黑 / 明亮界面模式 (/theme light|dark)"),
        ("/ui", t("cmd.ui")),
        ("/browser", t("cmd.browser")),
        ("/mode chat", t("cmd.mode_chat")),
        ("/mode task", t("cmd.mode_task")),
        ("/web", t("cmd.web")),
        ("/raw", t("cmd.raw")),
        ("/trace", t("cmd.trace")),
        ("/copy", t("cmd.copy")),
        ("/lang", t("cmd.lang")),
        ("/cls", "仅清空当前终端屏幕（不清空网页对话）"),
        ("/help", t("cmd.help")),
        ("/exit", t("cmd.exit")),
    ]


SLASH_COMMANDS: list[Tuple[str, str]] = get_slash_commands()


_THINK_SUBS: list[Tuple[str, str]] = [
    ("low", "低 · 快速、高效"),
    ("medium", "中 · 深度适中"),
    ("high", "高 · 超级详尽"),
    ("auto", "自动 · 根据需求调整"),
]
_PERM_SUBS: list[Tuple[str, str]] = [
    ("readonly", "[只读] 禁自动附带 MCP，禁自动放行"),
    ("ask", "[询问] 需终端按 y/a/n 或网页确认"),
    ("auto", "[自动] 开启 Always Allow 全自动执行"),
]
_MCP_LSM_SUBS: list[Tuple[str, str]] = [
    ("status", "查看工作区、固定域名与进程状态"),
    ("url", "复制 MCP Server 地址到剪贴板"),
    ("pin", "复制 OAuth Admin PIN（零明文回显）"),
    ("token", "复制当前会话 Bearer Token（零明文回显）"),
    ("start", "启动单机 local-shell-mcp 与隧道"),
    ("restart", "重启单机 local-shell-mcp 与隧道"),
    ("stop", "停止单机 local-shell-mcp 并关闭隧道"),
]
_COMPACT_SUBS: list[Tuple[str, str]] = [
    ("status", "查看自动滚存阈值、留存比例与归档/删旧开关"),
    ("threshold 60", "设置自动滚存触发阈值（30~95%）"),
    ("retain 15", "设置最近原文留存比例（0~40%，其余压缩）"),
    ("auto on", "开启达阈值自动滚存交接"),
    ("auto off", "关闭自动滚存交接"),
    ("archive on", "交接时本地归档完整旧会话"),
    ("delete on", "交接后自动删除网页端旧会话"),
    ("delete off", "交接后保留网页端旧会话"),
    ("resume on", "启动默认续接上次会话"),
    ("resume off", "启动保持空白新会话"),
]
_REWIND_SUBS: list[Tuple[str, str]] = [
    ("save", "保存当前 Git 工作区安全快照"),
    ("list", "列出已保存的快照列表"),
    ("restore", "回滚工作区到指定快照 ID"),
]

SLASH_SUBCOMMANDS: Dict[str, list[Tuple[str, str]]] = {
    "/think": _THINK_SUBS,
    "/effort": _THINK_SUBS,
    "/mode": [
        ("chat", "对话模式 · 开放全部模型与思考等级"),
        ("task", "任务模式 · 网页端自主代理"),
    ],
    "/permissions": _PERM_SUBS,
    "/perm": _PERM_SUBS,
    "/mcp": _MCP_LSM_SUBS,
    "/lsm": _MCP_LSM_SUBS,
    "/browser": [
        ("show", "将后台 Gemini 网页窗口显示到桌面"),
        ("hide", "将 Gemini 网页窗口隐藏到后台"),
        ("start", "误关浏览器后重新拉起专用窗口"),
    ],
    "/trace": [
        ("on", "默认展开完整思考过程"),
        ("off", "折叠为单行摘要（Ctrl+T 查看）"),
        ("hide", "完全隐藏思考过程，仅输出正文"),
        ("cycle", "循环切换思考轨迹显示模式"),
    ],
    "/rewind": _REWIND_SUBS,
    "/checkpoint": _REWIND_SUBS,
    "/plan": [
        ("status", "查看当前只读规划状态"),
        ("run", "开始执行已确认的规划方案"),
        ("goal", "将规划方案转为自主 /goal 长任务"),
        ("off", "退出规划模式"),
    ],
    "/goal": [
        ("list", "列出历史长任务记录"),
        ("status", "查看当前/最近长任务状态"),
        ("resume", "恢复上次暂停的长任务"),
        ("help", "查看 /goal 全部参数说明"),
    ],
    "/memory": [
        ("on", "开启 GEMINI.md / AGENTS.md 自动注入"),
        ("off", "关闭项目记忆文件自动注入"),
    ],
    "/compact": _COMPACT_SUBS,
    "/handoff": _COMPACT_SUBS,
    "/clear": [
        ("screen", "仅清屏（保留当前网页会话不重置）"),
    ],
    "/copy": [
        ("last", "复制最近一条 Gemini 完整回复（Markdown）"),
        ("code", "复制最近一段代码块"),
        ("prompt", "复制最近一次发送的提问"),
    ],
    "/queue": [
        ("list", "查看当前待发队列"),
        ("clear", "清空全部待发排队消息"),
        ("pop", "撤销最后一条排队消息"),
    ],
    "/lang": [
        ("zh", "简体中文界面"),
        ("en", "English UI"),
    ],
    "/theme": [
        ("light", "明亮模式 · 暖米纸白 + 墨黑硬框 + 玫粉点缀"),
        ("dark", "暗黑模式 · 夜黑 + 蓝紫粉霓虹硬边"),
        ("toggle", "在暗黑与明亮模式之间切换"),
    ],
    "/tui": [
        ("classic", "切回经典 readline 终端模式"),
    ],
}

MENTION_COMPLETIONS: list[Tuple[str, str]] = [
    ("@file:", "注入单个本地源码文件（如 @file:bridge/cli.py）"),
    ("@dir:", "只读打包指定目录树与源码（如 @dir:bridge/static）"),
    ("@repo", "只读打包当前工作区代码供 1M 长上下文分析（自动跳过密钥）"),
    ("@git", "注入当前仓库 git status + git diff 上下文"),
    ("@img:", "附加本地图片（含空格加引号；也可直接 Alt+V / 右键贴图）"),
    ("@video:", "附加本地视频（.mp4/.webm ≤25MB）"),
]

SLASH_INLINE_HINTS: Dict[str, str] = {
    "/clear": "/clear  ·  清屏并开启全新空白对话（仅清屏用 /cls 或 /clear screen）",
    "/compact": "/compact [status|threshold 60|retain 15|auto|archive|delete|resume]  ·  压缩滚存上下文（同 /handoff）",
    "/handoff": "/handoff  ·  同 /compact，压缩滚存并交接到新会话",
    "/context": "/context  ·  查看当前上下文占用比例、滚存阈值与记忆留存策略",
    "/resume": "/resume [编号|关键词]  ·  列出或切回历史会话（如 /resume 1，同 /history）",
    "/think": "/think <low|medium|high|auto>  ·  切换思考深度（同 /effort）",
    "/effort": "/effort <low|medium|high|auto>  ·  切换思考深度（同 /think）",
    "/model": "/model <模型名>  ·  模糊切换网页端模型，如 /model Neon 或 /model Carbon",
    "/mode": "/mode <chat|task>  ·  chat 开放全部模型与思考等级；task 为网页自主任务模式",
    "/permissions": "/permissions <readonly|ask|auto>  ·  切换权限模式（同 /perm，也可 Shift+Tab 循环）",
    "/perm": "/perm <readonly|ask|auto>  ·  切换权限模式（同 /permissions / Shift+Tab）",
    "/theme": "/theme [light|dark|toggle]  ·  切换暗黑/明亮界面（与伴生控制窗双向同步）",
    "/mcp": "/mcp [status|url|pin|restart|stop] 管理单机 LSM，或 /mcp <指令> 本轮调用工具",
    "/lsm": "/lsm [status|url|pin|token|start|restart|stop]  ·  同 /mcp 隧道管理",
    "/browser": "/browser [show|hide|start]  ·  显隐或误关后重启后台 Gemini 窗口",
    "/cd": "/cd <目录路径>  ·  切换只读分析工作区（同 /add-dir，支持拖入文件夹）",
    "/add-dir": "/add-dir <目录路径>  ·  同 /cd，切换工作区目录",
    "/copy": "/copy [last|code|prompt|<轮次>]  ·  复制完整回复或代码块（生成期间也可立即执行）",
    "/steer": "/steer <纠偏内容>  ·  生成期间一键打断当前回复并立即插话改向（也可用 Alt+S）",
    "/queue": "/queue [list|pop|clear]  ·  查看或清理生成期间排队的待发消息（生成期间直接回车即排队）",
    "/review": "/review [关注重点]  ·  只读审查当前 Git 未提交 Diff",
    "/usage": "/usage  ·  同步官方额度并显示本地 5h / 今日账本（同 /cost）",
    "/cost": "/cost  ·  同 /usage，同步官方额度与本地用量账本",
    "/status": "/status  ·  查看桥接与连接诊断（同 /doctor）",
    "/doctor": "/doctor  ·  同 /status，查看桥接与连接诊断",
    "/reload": "/reload  ·  热重载 Chrome 扩展（改完扩展脚本后无需手动进扩展页）",
    "/plan": "/plan <任务描述> | status | run | goal | off  ·  先只读规划再执行",
    "/goal": "/goal <目标> [--verify \"命令\"] [--max 12] | list | resume",
    "/rewind": "/rewind save [备注] | list | restore <id>  ·  Git 快照回滚（同 /checkpoint）",
    "/checkpoint": "/checkpoint save [备注] | list | restore <id>  ·  同 /rewind",
}


class SlashCompleter(Completer):
    def __init__(self, extra_provider=None, state_provider=None) -> None:
        self._extra_provider = extra_provider
        self._state_provider = state_provider

    def _dynamic_models(self) -> list[Tuple[str, str]]:
        out: list[Tuple[str, str]] = []
        if callable(self._state_provider):
            try:
                st = self._state_provider() or {}
                ext = st.get("extension") or {}
                active = str(ext.get("active_model") or "").strip().lower()
                for m in ext.get("available_models") or []:
                    s = str(m or "").strip()
                    if not s or re.match(r"^(?:thinking\s*level\b|思考等级|思考深度|思考级别)", s, re.I):
                        continue
                    short = s.split("—")[-1].strip() if "—" in s else s
                    short_clean = re.sub(r"\s*\(locked\)$", "", short, flags=re.I).strip()
                    tag = " *(当前)*" if (active and (short_clean.lower() == active or s.lower() == active)) else ""
                    out.append((short_clean or s, s + tag))
            except Exception:
                pass
        if not out:
            out = [
                ("Auto", "自动 — 根据需求调整回答"),
                ("Helium", "日常帮助 — Helium"),
                ("Neon", "更深入的分析 — Neon"),
                ("Carbon", "代码和复杂工作 — Carbon"),
            ]
        return out

    def get_completions(self, document, complete_event) -> Iterable[Completion]:
        before = document.text_before_cursor

        # 1) Contextual '@' mention completions anywhere in the prompt
        m_at = re.search(r"(?:^|\s)(@[A-Za-z0-9_:]*)$", before)
        if m_at:
            token = m_at.group(1)
            tlow = token.lower()
            for item, desc in MENTION_COMPLETIONS:
                if item.lower().startswith(tlow) or tlow == "@":
                    yield Completion(
                        item,
                        start_position=-len(token),
                        display=item,
                        display_meta=desc,
                    )
            return

        stripped = before.lstrip()
        if not stripped.startswith("/"):
            return

        # 2) Subcommand / argument completion once user types '/cmd '
        if " " in stripped:
            head, rest = stripped.split(" ", 1)
            head_low = head.lower()
            arg_low = rest.lstrip().lower()
            replace_len = len(rest.lstrip()) if rest.strip() else 0
            sub_entries: Optional[list[Tuple[str, str]]] = None
            if head_low == "/model":
                sub_entries = self._dynamic_models()
            elif head_low in SLASH_SUBCOMMANDS:
                sub_entries = SLASH_SUBCOMMANDS[head_low]
            if sub_entries:
                for sub_val, sub_desc in sub_entries:
                    if not arg_low or sub_val.lower().startswith(arg_low) or arg_low in sub_desc.lower():
                        yield Completion(
                            sub_val,
                            start_position=-replace_len,
                            display=f"{head_low} {sub_val}",
                            display_meta=sub_desc,
                        )
            return

        # 3) Smart top-level '/' completion (prefix matches first, then fuzzy/Chinese keyword matches)
        low = stripped.lower()
        entries = list(get_slash_commands())
        if callable(self._extra_provider):
            try:
                entries.extend(self._extra_provider())
            except Exception:
                pass
        # Also include high-frequency shortcuts & Claude Code aliases when fuzzy searching
        shortcut_entries = [
            ("/mcp url", "快捷复制固定 MCP 地址"),
            ("/mcp pin", "快捷复制 OAuth Admin PIN（零回显）"),
            ("/mcp restart", "快捷重启单机 LSM 与隧道"),
            ("/think low", "切到低思考深度（快速高效）"),
            ("/think medium", "切到中思考深度（深度适中）"),
            ("/think high", "切到高思考深度（超级详尽）"),
            ("/effort", "同 /think，查看或切换思考深度"),
            ("/cost", "同 /usage，查看额度与本地消耗"),
            ("/doctor", "同 /status，查看桥接与连接诊断"),
            ("/add-dir", "同 /cd，切换当前代码工作区"),
            ("/handoff", "同 /compact，压缩滚存上下文"),
            ("/new", "同 /clear，开启空白新对话"),
            ("/perm", "同 /permissions，切换权限模式"),
            ("/checkpoint", "同 /rewind，Git 快照回滚"),
        ]
        seen_cmds: set[str] = set()
        prefix_hits: list[Tuple[str, str]] = []
        fuzzy_hits: list[Tuple[str, str]] = []
        query = low[1:]

        for cmd, desc in entries + shortcut_entries:
            cl = cmd.lower()
            if cl in seen_cmds:
                continue
            seen_cmds.add(cl)
            if cl.startswith(low):
                prefix_hits.append((cmd, desc))
            elif query and (query in cl or query in desc.lower()):
                fuzzy_hits.append((cmd, desc))

        for cmd, desc in prefix_hits + fuzzy_hits:
            yield Completion(
                cmd,
                start_position=-len(stripped),
                display=cmd,
                display_meta=desc,
            )


def load_connection() -> Tuple[str, str]:
    host, port = "127.0.0.1", 18765
    if CONFIG_PATH.exists():
        try:
            cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            host = str(cfg.get("host") or host)
            port = int(cfg.get("port") or port)
        except Exception:
            pass
    token = ""
    if SECRETS_PATH.exists():
        try:
            sec = json.loads(SECRETS_PATH.read_text(encoding="utf-8"))
            token = str(sec.get("bridge_token") or "")
        except Exception:
            pass
    return f"http://{host}:{port}", token


def fetch_state(client: httpx.Client, base_url: str) -> Optional[Dict[str, Any]]:
    try:
        r = client.get(f"{base_url}/api/state", timeout=1.2)
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return None


def _read_solo_lsm_badge() -> str:
    """Read optional D:\\LSM-Standalone\\runtime\\session.json to show fixed/ephemeral MCP badge."""
    sess_path = Path(r"D:\LSM-Standalone\runtime\session.json")
    if not sess_path.exists():
        return ""
    try:
        data = json.loads(sess_path.read_text(encoding="utf-8"))
        prov = str(data.get("tunnel_provider") or "").lower()
        if prov == "tailscale":
            return "MCP 固定域名"
        if data.get("mcp_url"):
            return "MCP 临时隧道"
    except Exception:
        pass
    return ""


_UI_THEME = "dark"

THEME_PALETTES: Dict[str, Dict[str, str]] = {
    "dark": {
        "bg": "#0b0d17",
        "fg": "#eef1fa",
        "cursor": "#f472b6",
        "border": "#5b4b8a",
        "rule": "#4c3d7a",
        "text": "#f1f5f9",
        "text_sec": "#cbd5e1",
        "muted": "#7c85a6",
        "dim": "#5b6385",
        "accent": "#f472b6",
        "cyan": "#38bdf8",
        "purple": "#c4b5fd",
        "ok": "#34d399",
        "warn": "#fbbf24",
        "err": "#fb7185",
        "code_border": "#7c3aed",
        "code_lang": "#22d3ee",
        "code_bg": "#1e293b",
        "code_fg": "#7dd3fc",
        "sel_bg": "#4c1d95",
        "sel_fg": "#ffffff",
        "menu_bg": "#111322",
        "menu_fg": "#e2e8f0",
        "menu_cur_bg": "#6d28d9",
        "menu_cur_fg": "#ffffff",
        "menu_meta_bg": "#0d0f1c",
        "menu_meta_fg": "#94a3b8",
        "menu_meta_cur_bg": "#4c1d95",
        "menu_meta_cur_fg": "#f5d0fe",
        "overlay_bg": "#0f1120",
        "pygments_style": "one-dark",
    },
    "light": {
        "bg": "#f6f4ee",
        "fg": "#18181b",
        "cursor": "#ff2e88",
        "border": "#18181b",
        "rule": "#18181b",
        "text": "#18181b",
        "text_sec": "#3f3f46",
        "muted": "#64646e",
        "dim": "#71717a",
        "accent": "#ff2e88",
        "cyan": "#2563eb",
        "purple": "#7c3aed",
        "ok": "#047857",
        "warn": "#b45309",
        "err": "#e11d48",
        "code_border": "#2563eb",
        "code_lang": "#2563eb",
        "code_bg": "#ebe7dc",
        "code_fg": "#1e3a8a",
        "sel_bg": "#bfdbfe",
        "sel_fg": "#18181b",
        "menu_bg": "#ffffff",
        "menu_fg": "#18181b",
        "menu_cur_bg": "#ff2e88",
        "menu_cur_fg": "#ffffff",
        "menu_meta_bg": "#f1efe8",
        "menu_meta_fg": "#52525b",
        "menu_meta_cur_bg": "#e61e75",
        "menu_meta_cur_fg": "#ffffff",
        "overlay_bg": "#ffffff",
        "pygments_style": "friendly",
    },
}


def get_ui_theme() -> str:
    return _UI_THEME


def set_ui_theme(theme: str) -> str:
    global _UI_THEME
    t_norm = str(theme or "dark").strip().lower()
    _UI_THEME = "light" if t_norm == "light" else "dark"
    return _UI_THEME


def theme_colors(theme: Optional[str] = None) -> Dict[str, str]:
    key = (theme or _UI_THEME or "dark").lower()
    return THEME_PALETTES["light" if key == "light" else "dark"]


def sync_wt_profile_scheme(theme: Optional[str] = None) -> None:
    """Keep dedicated Windows Terminal profile 'Gemini Web Bridge' colorScheme in sync with light/dark theme."""
    if os.name != "nt":
        return
    t_norm = (theme or _UI_THEME or "dark").lower()
    target_scheme = "Gemini Riso Light" if t_norm == "light" else "Gemini Neon Pixel"
    local_app = os.environ.get("LOCALAPPDATA") or ""
    if not local_app:
        return
    candidates = [
        Path(local_app) / "Packages" / "Microsoft.WindowsTerminal_8wekyb3d8bbwe" / "LocalState" / "settings.json",
        Path(local_app) / "Packages" / "Microsoft.WindowsTerminalPreview_8wekyb3d8bbwe" / "LocalState" / "settings.json",
    ]
    for sp in candidates:
        if not sp.is_file():
            continue
        try:
            data = json.loads(sp.read_text(encoding="utf-8-sig"))
            plist = ((data.get("profiles") or {}).get("list")) if isinstance(data, dict) else None
            if not isinstance(plist, list):
                continue
            changed = False
            for prof in plist:
                if isinstance(prof, dict) and (
                    prof.get("guid") == "{a9e4c812-7b3d-4f6a-9c5e-2d8f1a6b4c90}"
                    or prof.get("name") == "Gemini Web Bridge"
                ):
                    if prof.get("colorScheme") != target_scheme:
                        prof["colorScheme"] = target_scheme
                        changed = True
                    break
            if changed:
                sp.write_text(json.dumps(data, ensure_ascii=False, indent=4) + "\n", encoding="utf-8")
        except Exception:
            pass
        break


def apply_terminal_osc_theme(theme: Optional[str] = None) -> None:
    """Emit OSC 11/10/12 sequences so Windows Terminal outer padding matches dark/light theme."""
    pal = theme_colors(theme)
    try:
        out = getattr(sys, "__stdout__", None) or sys.stdout
        if out and hasattr(out, "write"):
            out.write(
                f"\033]11;{pal['bg']}\007"
                f"\033]10;{pal['fg']}\007"
                f"\033]12;{pal['cursor']}\007"
            )
            out.flush()
    except Exception:
        pass
    sync_wt_profile_scheme(theme)


def format_model_display(raw_model: Optional[str]) -> str:
    """Normalize short Gemini Web codenames (e.g. Neon -> Gemini Neon) cleanly."""
    s = str(raw_model or "").strip()
    if not s or s.lower() in {"web", "unknown"}:
        return "Gemini Web"
    if "—" in s:
        s = s.split("—")[-1].strip()
    s = re.sub(r"\s*\(locked\)$", "", s, flags=re.I).strip()
    if s.lower().startswith("gemini"):
        return s
    if s in {"自动", "Auto", "auto"}:
        return "Gemini Auto"
    return f"Gemini {s}"


def _render_emblem_lines() -> list[Text]:
    """Render a classic 10x8 retro GameBoy-style pocket console (4 terminal rows, black/blue/purple/pink)."""
    bitmap = [
        ".LLLLLLLL.",
        "LDDDDDDDDV",
        "LDPBCCBBDV",
        "LDBBWWBBDV",
        "LDDDDDDDDV",
        "LVKVVVVVMV",
        "LKKKVVVMVV",
        ".VKVVVVV..",
    ]
    palette = {
        "L": "#8b7ec8",  # top/left bevel highlight (retro lavender-gray)
        "V": "#5b4b8a",  # console body (dark retro purple)
        "D": "#241d42",  # recessed screen bezel
        "B": "#0c1938",  # backlit midnight-blue LCD screen
        "C": "#22d3ee",  # glowing cyan pixel sprite on LCD
        "W": "#f8fafc",  # bright pixel core on LCD
        "P": "#f472b6",  # power LED dot (neon pink)
        "M": "#f472b6",  # A / B arcade buttons (neon pink)
        "K": "#090b14",  # classic D-pad cross
    }
    rows: list[Text] = []
    for y in range(0, len(bitmap), 2):
        top = bitmap[y]
        bot = bitmap[y + 1]
        t_row = Text()
        for ch_t, ch_b in zip(top, bot):
            ct = palette.get(ch_t)
            cb = palette.get(ch_b)
            if ct and cb:
                if ct == cb:
                    t_row.append("█", style=ct)
                else:
                    t_row.append("▀", style=f"{ct} on {cb}")
            elif ct:
                t_row.append("▀", style=ct)
            elif cb:
                t_row.append("▄", style=cb)
            else:
                t_row.append(" ")
        rows.append(t_row)
    return rows


def render_resumed_session_card(
    title: str,
    turns: int,
    ctx_pct: int,
    preview: Optional[list[Dict[str, Any]]] = None,
    *,
    width: Optional[int] = None,
    syncing: bool = False,
) -> list[Text]:
    """Build a crisp retro-console resumed session box with strict single-line alignment."""
    term_w = width if width is not None else max(60, shutil.get_terminal_size((96, 30)).columns - 2)
    max_body_cols = max(32, min(term_w - 15, 76))
    clean_title = _truncate_for_cols(title or ("Last Session" if get_language() == "en" else "最近会话"), max(20, max_body_cols - 18))

    pal = theme_colors()
    is_en = get_language() == "en"
    hdr_lbl = (
        ("Resuming Last Session" if syncing else "Resumed Last Session")
        if is_en
        else ("正在续接上次会话" if syncing else "已续接上次会话")
    )
    stat_str = (
        f"  ({turns} turns / {ctx_pct}%{' · syncing…' if syncing else ''})"
        if is_en
        else f"  ({turns} 轮 / {ctx_pct}%{' · 同步中…' if syncing else ''})"
    )
    lines: list[Text] = []
    lines.append(
        Text.assemble(
            ("  ┌─ ", pal["border"]),
            (hdr_lbl, f"bold {pal['text']}"),
            ("  ·  ", pal["border"]),
            (clean_title, pal["cyan"] if get_ui_theme() == "light" else pal["purple"]),
            (stat_str, pal["muted"]),
        )
    )
    if preview:
        for item in preview[-4:]:
            role = str(item.get("role") or "user")
            raw_txt = re.sub(r"\s+", " ", str(item.get("text") or "")).strip()
            if not raw_txt:
                continue
            txt = _truncate_for_cols(raw_txt, max_body_cols)
            if role == "user":
                lines.append(
                    Text.assemble(
                        ("  │ ", pal["border"]),
                        ("You    " if is_en else "你     ", f"bold {pal['accent']}"),
                        (txt, pal["text"]),
                    )
                )
            else:
                lines.append(
                    Text.assemble(
                        ("  │ ", pal["border"]),
                        ("Gemini ", f"bold {pal['cyan']}"),
                        (txt, pal["text_sec"]),
                    )
                )
    else:
        lines.append(
            Text.assemble(
                ("  │ ", pal["border"]),
                ("Context ready — continue typing directly" if is_en else "历史上下文已就绪，可直接继续对话", pal["muted"]),
            )
        )
    lines.append(
        Text.assemble(
            ("  └─ ", pal["border"]),
            ("/clear", f"bold {pal['text']}"),
            (" new chat  ·  " if is_en else " 开启空白新对话  ·  ", pal["muted"]),
            ("/resume", f"bold {pal['text']}"),
            (" history  ·  " if is_en else " 切换历史  ·  ", pal["muted"]),
            ("/compact", f"bold {pal['text']}"),
            (" compact" if is_en else " 压缩滚存", pal["muted"]),
        )
    )
    return lines


def print_banner(console: Console, base_url: str, st: Optional[Dict[str, Any]]) -> None:
    ext = (st or {}).get("extension") or {}
    cfg = (st or {}).get("config") if isinstance((st or {}).get("config"), dict) else {}
    sess = (st or {}).get("session") if isinstance((st or {}).get("session"), dict) else {}
    is_en = get_language(cfg) == "en"

    model = format_model_display(ext.get("active_model"))
    raw_think = ext.get("thinking_level") or str(cfg.get("thinking_level") or "")
    think_map = (
        {"low": "Low", "medium": "Med", "high": "High", "auto": "Auto", "低": "Low", "中": "Med", "高": "High", "自动": "Auto"}
        if is_en
        else {"low": "低", "medium": "中", "high": "高", "auto": "自动"}
    )
    think_lbl = think_map.get(raw_think.strip().lower(), raw_think.strip()) if raw_think else ""
    think = (f" · Think:{think_lbl}" if is_en else f" · 思考:{think_lbl}") if think_lbl else ""
    default_mode = str(cfg.get("gemini_mode") or "chat").title()
    sess_turns = int(sess.get("turn_count") or 0)
    mode = default_mode if (sess_turns == 0 and default_mode in {"Chat", "Task"}) else (ext.get("chat_mode") or default_mode)
    profile = (st or {}).get("active_profile") or "default"
    lsm_badge = _read_solo_lsm_badge()
    if lsm_badge and is_en:
        lsm_badge = "MCP Fixed" if "固定" in lsm_badge else "MCP Tunnel"

    sub_parts = [f"{model}{think}", mode, f"profile:{profile}"]
    if lsm_badge:
        sub_parts.append(lsm_badge)

    cg = cfg.get("context_guard") if isinstance(cfg.get("context_guard"), dict) else {}
    auto_resume = bool(cg.get("auto_resume_last_chat", True))
    auto_handoff = bool(cg.get("auto_handoff", True))
    thr_pct = int(cg.get("auto_handoff_threshold_pct", 60))
    retain_pct = int(cg.get("retain_recent_pct", 15))
    del_old = bool(cg.get("delete_old_chat_after_handoff", False))
    if is_en:
        handoff_tag = (
            f"Auto-compact {thr_pct}% · Keep {retain_pct}% · {'Delete old' if del_old else 'Keep old web'}"
            if auto_handoff
            else f"Manual compact · Keep {retain_pct}% recent"
        )
    else:
        handoff_tag = (
            f"自动滚存 {thr_pct}% · 留 {retain_pct}% 原文 · {'删旧网页' if del_old else '留旧网页'}"
            if auto_handoff
            else f"手动滚存 · 留 {retain_pct}% 原文"
        )

    pal = theme_colors()
    emblem_rows = _render_emblem_lines()
    meta_lines = [
        Text.assemble(("Gemini Web Bridge ", f"bold {pal['text']}"), (f"v{CLI_VERSION}", pal["muted"]), ("  ·  ", pal["border"]), (base_url, pal["dim"])),
        Text(" · ".join(sub_parts), style=pal["text_sec"]),
        Text.assemble(("Workspace  " if is_en else "工作区  ", pal["muted"]), (str(Path.cwd()), pal["text"])),
        Text.assemble(("Memory     " if is_en else "记忆    ", pal["muted"]), (handoff_tag, pal["text_sec"])),
    ]

    # Retro double-border header box adapting cleanly to dark/light mode
    box_w = min(max(66, shutil.get_terminal_size((96, 30)).columns - 6), 88)
    border_col = pal["border"]
    console.print()
    console.print(Text("  ╔" + "═" * box_w + "╗", style=border_col))
    for art, meta in zip(emblem_rows, meta_lines):
        inner = Text(" ")
        inner.append_text(art)
        inner.append("   ")
        inner.append_text(meta)
        pad = max(0, box_w - cell_len(inner.plain))
        if cell_len(inner.plain) > box_w:
            inner = Text(_truncate_for_cols(inner.plain, box_w), style=pal["text"])
            pad = max(0, box_w - cell_len(inner.plain))
        row = Text("  ║", style=border_col)
        row.append_text(inner)
        row.append(" " * pad)
        row.append("║", style=border_col)
        console.print(row)
    console.print(Text("  ╚" + "═" * box_w + "╝", style=border_col))

    # Session resume card or concise status
    resumed = sess.get("last_resumed_session") if isinstance(sess.get("last_resumed_session"), dict) else None
    last_s = sess.get("last_session") if isinstance(sess.get("last_session"), dict) else None
    if auto_resume:
        if resumed and resumed.get("ok"):
            r_title = str(resumed.get("title") or ("Last Session" if is_en else "最近会话"))
            r_turns = int(sess.get("turn_count") or resumed.get("turns") or 0)
            r_pct = int(sess.get("context_pct") or 0)
            for ln in render_resumed_session_card(r_title, r_turns, r_pct, resumed.get("preview")):
                console.print(ln)
        elif last_s and isinstance(last_s.get("preview"), list) and last_s.get("preview"):
            # Instant zero-wait session preview from cached logs/last_session.json while Chrome finishes hydrating
            raw_last_t = str(last_s.get("title") or "").strip()
            valid_last_t = raw_last_t and not re.fullmatch(r"[0-9a-f]{12,}", raw_last_t, re.I)
            r_title = raw_last_t if valid_last_t else ("Last Session" if is_en else "最近会话")
            r_turns = int(last_s.get("turns") or 0)
            r_pct = int(last_s.get("ctx_pct") or 0)
            for ln in render_resumed_session_card(r_title, r_turns, r_pct, last_s.get("preview"), syncing=True):
                console.print(ln)
        else:
            raw_last_t = str((last_s or {}).get("title") or "").strip()
            valid_last_t = raw_last_t and not re.fullmatch(r"[0-9a-f]{12,}", raw_last_t, re.I)
            if is_en:
                last_hint = f'"{raw_last_t}"' if valid_last_t else "last session"
                console.print(
                    Text.assemble(
                        ("  · ", pal["accent"]),
                        (f"Auto-resuming {last_hint}…  ", pal["text_sec"]),
                        ("/clear", f"bold {pal['text']}"), (" new chat · ", pal["muted"]),
                        ("/resume", f"bold {pal['text']}"), (" history", pal["muted"]),
                    )
                )
            else:
                last_hint = f"「{raw_last_t}」" if valid_last_t else "上次会话"
                console.print(
                    Text.assemble(
                        ("  · ", pal["accent"]),
                        (f"正在自动续接{last_hint}…  ", pal["text_sec"]),
                        ("/clear", f"bold {pal['text']}"), (" 开新对话 · ", pal["muted"]),
                        ("/resume", f"bold {pal['text']}"), (" 切换历史", pal["muted"]),
                    )
                )
    else:
        if is_en:
            console.print(
                Text.assemble(
                    ("  · ", pal["muted"]),
                    ("Blank chat  ", pal["text_sec"]),
                    ("/resume 1", f"bold {pal['text']}"), (" resume last · ", pal["muted"]),
                    ("/compact resume on", f"bold {pal['text']}"), (" auto-resume on startup", pal["muted"]),
                )
            )
        else:
            console.print(
                Text.assemble(
                    ("  · ", pal["muted"]),
                    ("空白新对话  ", pal["text_sec"]),
                    ("/resume 1", f"bold {pal['text']}"), (" 续接上次 · ", pal["muted"]),
                    ("/compact resume on", f"bold {pal['text']}"), (" 开启启动续接", pal["muted"]),
                )
            )

    if is_en:
        console.print(
            Text.assemble(
                ("  Cmds  ", pal["muted"]),
                ("/", f"bold {pal['text']}"), (" menu  ", pal["muted"]),
                ("/compact", f"bold {pal['text']}"), (" compact  ", pal["muted"]),
                ("/context", f"bold {pal['text']}"), (" ctx  ", pal["muted"]),
                ("/mcp", f"bold {pal['text']}"), (" tools  ", pal["muted"]),
                ("/ui", f"bold {pal['text']}"), (" panel  ", pal["muted"]),
                ("/theme", f"bold {pal['text']}"), (" theme  ", pal["muted"]),
                ("/clear", f"bold {pal['text']}"), (" new", pal["muted"]),
            )
        )
        console.print(
            Text.assemble(
                ("  Keys  ", pal["muted"]),
                ("Shift+Tab", f"bold {pal['text']}"), (" perm  ", pal["muted"]),
                ("2×Esc", f"bold {pal['text']}"), (" abort  ", pal["muted"]),
                ("Alt+V/R-Click", f"bold {pal['text']}"), (" file/img  ", pal["muted"]),
                ("Ctrl+V", f"bold {pal['text']}"), (" paste  ", pal["muted"]),
                ("Drag+Ctrl+C", f"bold {pal['text']}"), (" copy", pal["muted"]),
            )
        )
    else:
        console.print(
            Text.assemble(
                ("  命令  ", pal["muted"]),
                ("/", f"bold {pal['text']}"), (" 菜单  ", pal["muted"]),
                ("/compact", f"bold {pal['text']}"), (" 压缩  ", pal["muted"]),
                ("/context", f"bold {pal['text']}"), (" 内存  ", pal["muted"]),
                ("/mcp", f"bold {pal['text']}"), (" 工具  ", pal["muted"]),
                ("/ui", f"bold {pal['text']}"), (" 小窗  ", pal["muted"]),
                ("/theme", f"bold {pal['text']}"), (" 明暗  ", pal["muted"]),
                ("/clear", f"bold {pal['text']}"), (" 新对话", pal["muted"]),
            )
        )
        console.print(
            Text.assemble(
                ("  操作  ", pal["muted"]),
                ("Shift+Tab", f"bold {pal['text']}"), (" 切权限  ", pal["muted"]),
                ("双击Esc", f"bold {pal['text']}"), (" 打断  ", pal["muted"]),
                ("Alt+V/右键", f"bold {pal['text']}"), (" 贴图/文件  ", pal["muted"]),
                ("Ctrl+V", f"bold {pal['text']}"), (" 粘贴折叠  ", pal["muted"]),
                ("拖选+Ctrl+C", f"bold {pal['text']}"), (" 复制", pal["muted"]),
            )
        )

    cached_upd = read_cached_update_status(PROJECT_ROOT, current_version=CLI_VERSION, config=cfg)
    if cached_upd and cached_upd.has_update and cached_upd.latest_version:
        console.print(
            t("cli.banner.update_available", latest=cached_upd.latest_version, current=CLI_VERSION)
        )
    if (st or {}).get("extension_connected") and is_extension_outdated(ext.get("version"), MIN_EXTENSION_VERSION):
        console.print(
            t("cli.banner.ext_outdated", ext_version=ext.get("version"), min_version=MIN_EXTENSION_VERSION)
        )
    console.print()


def print_help(console: Console) -> None:
    quick_tips = Text.assemble(
        (t("cli.help.quick_start_header"), "bold #60a5fa"),
        (t("cli.help.step1_prefix"), "#cbd5e1"), ("/browser", "bold #7dd3fc"), (t("cli.help.step1_mid"), "#cbd5e1"), ("extension/", "bold #7dd3fc"), (t("cli.help.step1_mid2"), "#cbd5e1"), ("/browser", "bold #7dd3fc"), (t("cli.help.step1_end"), "#cbd5e1"),
        (t("cli.help.step2_prefix"), "#cbd5e1"), ("/web", "bold #7dd3fc"), (t("cli.help.step2_mid1"), "#cbd5e1"), ("@img:", "bold #7dd3fc"), (t("cli.help.step2_mid2"), "#cbd5e1"), ("/history", "bold #7dd3fc"), (t("cli.help.step2_end"), "#cbd5e1"),
        (t("cli.help.step3_prefix"), "#cbd5e1"), ("/ui", "bold #7dd3fc"), (t("cli.help.step3_mid"), "#cbd5e1"), ("local-shell-mcp", "bold #c084fc"), (t("cli.help.step3_end"), "#cbd5e1"),
        (t("cli.help.step4_prefix"), "#cbd5e1"),
        ("Ctrl+T", "bold #facc15"), (t("cli.help.sc_trace"), "#94a3b8"),
        ("F2 / Ctrl+O", "bold #facc15"), (t("cli.help.sc_hide"), "#94a3b8"),
        ("Ctrl+C", "bold #facc15"), (t("cli.help.sc_abort"), "#94a3b8"),
        ("Shift+Enter / Ctrl+J / Alt+Enter", "bold #facc15"), (t("cli.help.sc_newline"), "#94a3b8"),
    )
    console.print(Panel(quick_tips, title=t("cli.help.panel_title"), border_style="#334155", padding=(0, 1)))

    tbl = Table(title=t("cli.help.table_title"), border_style="#334155", header_style="bold #93c5fd")
    tbl.add_column(t("cli.help.col_command"), style="bold #60a5fa", no_wrap=True)
    tbl.add_column(t("cli.help.col_description"), style="#e2e8f0")
    for cmd, desc in get_slash_commands():
        tbl.add_row(cmd, desc)
    tbl.add_row('@file:<path>', t("cli.help.mention_file"))
    tbl.add_row('@dir:<path>', t("cli.help.mention_dir"))
    tbl.add_row('@repo', t("cli.help.mention_repo"))
    tbl.add_row('@git', t("cli.help.mention_git"))
    tbl.add_row('@img:<path>', t("cli.help.mention_img"))
    tbl.add_row('@video:<path>', t("cli.help.mention_video"))
    tbl.add_row('?', t("cli.help.mention_q"))
    console.print(tbl)


def build_bottom_toolbar(state_cache: Dict[str, Any], client: httpx.Client, base_url: str) -> HTML:
    now = time.monotonic()
    if now - state_cache.get("ts", 0.0) >= 1.5:
        state_cache["data"] = fetch_state(client, base_url)
        state_cache["ts"] = now

    cols = max(40, shutil.get_terminal_size((100, 30)).columns)
    rule_line = f"<style fg='#3f4654'>{'─' * cols}</style>\n"

    st = state_cache.get("data")
    if not st or not st.get("ok"):
        return HTML(rule_line + " " + t("cli.status.offline_html"))

    ext = st.get("extension") or {}
    connected = bool(st.get("extension_connected"))
    sess = st.get("session") or {}
    off = (st.get("usage") or {}).get("official") or {}

    chunks = []
    if not connected:
        chunks.append(f"<style fg='#f87171'>● {t('cli.status.ext_disconnected').lstrip('● ')}</style>")
    elif sess.get("busy"):
        chunks.append(f"<style fg='#fbbf24'>● {t('cli.status.generating').lstrip('● ')}</style>")
    else:
        chunks.append(f"<style fg='#4ade80'>●</style> <style fg='#cbd5e1'>{t('cli.status.connected').lstrip('● ')}</style>")

    model = ext.get("active_model") or "Web"
    think = f" · {ext['thinking_level']}" if ext.get("thinking_level") else ""
    default_mode = str(((st or {}).get("config") or {}).get("gemini_mode") or "chat").title()
    mode = ext.get("chat_mode") or default_mode
    chunks.append(f"<style fg='#c4b5fd'><b>{model}</b></style><style fg='#94a3b8'>{think} · {mode}</style>")

    turns = int(sess.get("turn_count") or 0)
    est_tok = int(sess.get("est_total_tokens") or 0)
    hard_tok = max(1, int(sess.get("hard_warn_tokens") or 250000))
    ctx_pct = min(100, round(est_tok / hard_tok * 100))
    level = sess.get("guard_level") or "ok"
    ctx_col = "#f87171" if (level == "hard" or ctx_pct >= 85) else ("#fbbf24" if (level == "soft" or ctx_pct >= 50) else "#7dd3fc")
    chunks.append(f"<style fg='{ctx_col}'>{t('cli.status.context', turns=turns, pct=ctx_pct)}</style>")

    cur_pct = off.get("currentPct")
    if isinstance(cur_pct, (int, float)):
        cur_rem = max(0, int(100 - cur_pct))
        c_col = "#f87171" if cur_rem <= 15 else ("#fbbf24" if cur_rem <= 40 else "#4ade80")
        chunks.append(f"<style fg='{c_col}'>{t('cli.status.quota_cur', pct=cur_rem)}</style>")

    lsm_badge = _read_solo_lsm_badge()
    if lsm_badge:
        chunks.append(f"<style fg='#38bdf8'>{lsm_badge}</style>")

    sep = "  <style fg='#475569'>·</style>  "
    return HTML(rule_line + "  " + sep.join(chunks) + "   <style fg='#64748b'>(/help)</style>")


def stream_plain(
    client: httpx.Client,
    base_url: str,
    token: str,
    prompt: str,
    *,
    json_output: bool = False,
) -> int:
    """Plain stdout streaming (or structured --json) for non-interactive -p mode."""
    expanded = expand_prompt_mentions(prompt, Path.cwd())
    url = f"{base_url}/v1beta/models/gemini-web:streamGenerateContent?alt=sse"
    headers = {"x-goog-api-key": token, "Content-Type": "application/json"}
    payload = {"contents": [{"role": "user", "parts": [{"text": expanded.prompt}]}]}
    answer_chunks: list[str] = []
    thought_chunks: list[str] = []
    try:
        with client.stream("POST", url, headers=headers, json=payload, timeout=None) as resp:
            if resp.status_code != 200:
                err_txt = resp.read().decode("utf-8", errors="replace")
                if json_output:
                    print(json.dumps({"ok": False, "status": resp.status_code, "error": err_txt}, ensure_ascii=False))
                else:
                    print(f"HTTP {resp.status_code}: {err_txt}", file=sys.stderr)
                return 1
            for line in resp.iter_lines():
                if not line or not line.startswith("data: "):
                    continue
                try:
                    frame = json.loads(line[6:])
                except Exception:
                    continue
                for cand in frame.get("candidates") or []:
                    for part in (cand.get("content") or {}).get("parts") or []:
                        txt = part.get("text")
                        if not txt:
                            continue
                        if part.get("thought"):
                            thought_chunks.append(txt)
                        else:
                            answer_chunks.append(txt)
                            if not json_output:
                                sys.stdout.write(txt)
                                sys.stdout.flush()
        if json_output:
            print(
                json.dumps(
                    {
                        "ok": True,
                        "answer": "".join(answer_chunks),
                        "thoughts": "".join(thought_chunks),
                    },
                    ensure_ascii=False,
                )
            )
        else:
            print()
        return 0
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        if json_output:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        else:
            print(f"Bridge connection error: {exc}", file=sys.stderr)
        return 1


def _highlight_code_raw(code_line: str, lang: str) -> str:
    """Syntax-highlight a single code line without left border prefix (for framed TUI code cards)."""
    try:
        lexer = get_lexer_by_name(lang, stripnl=False) if lang else TextLexer(stripnl=False)
    except Exception:
        lexer = TextLexer(stripnl=False)
    is_light = get_ui_theme() == "light"
    formatter = TerminalTrueColorFormatter(style="friendly" if is_light else "one-dark")
    return pygments_highlight(code_line, lexer, formatter).rstrip("\r\n")


def _highlight_code_line(code_line: str, lang: str) -> str:
    """Syntax-highlight a single code line adapting to dark/light UI theme."""
    is_light = get_ui_theme() == "light"
    highlighted = _highlight_code_raw(code_line, lang)
    bar = "\033[38;2;37;99;235m│\033[0m" if is_light else "\033[38;2;124;58;237m│\033[0m"
    return f"{bar}  {highlighted}\033[0m\n"


def _format_inline_spans(text: str, *, base_ansi: str, is_light: bool) -> str:
    """Format inline Markdown (links, inline code, bold, subtle emphasis) with clean hierarchy & CJK safety."""
    if not text:
        return ""
    bold_ansi = "\033[1;38;2;9;9;11m" if is_light else "\033[1;38;2;248;250;252m"
    code_ansi = "\033[38;2;30;58;138;48;2;235;231;220m" if is_light else "\033[38;2;147;197;253;48;2;24;32;54m"
    link_ansi = "\033[4;38;2;37;99;235m" if is_light else "\033[4;38;2;96;165;250m"
    url_ansi = "\033[38;2;113;113;122m" if is_light else "\033[38;2;100;116;139m"
    note_ansi = "\033[38;2;100;100;110m" if is_light else "\033[38;2;148;163;184m"

    # Protect inline code spans first so asterisks inside code are never misinterpreted as bold/italic
    code_slots: list[str] = []

    def _stash_code(m: re.Match[str]) -> str:
        idx = len(code_slots)
        inner = m.group(1)
        code_slots.append(f"{code_ansi} {inner} \033[0m{base_ansi}")
        return f"\x00CODE{idx}\x00"

    out = re.sub(r"`([^`]+)`", _stash_code, text)

    # Markdown links [label](https://...)
    out = re.sub(
        r"\[([^\]]+)\]\((https?://[^)]+)\)",
        lambda m: f"{link_ansi}{m.group(1)}\033[0m{url_ansi} ({m.group(2)})\033[0m{base_ansi}",
        out,
    )

    # Bold **...** (handles CJK punctuation cleanly; non-greedy across single line)
    out = re.sub(
        r"\*\*(.+?)\*\*",
        lambda m: f"{bold_ansi}{m.group(1)}\033[0m{base_ansi}",
        out,
    )

    # Subtle *...* note text (render upright muted color, never raw asterisks or slanted italics)
    out = re.sub(
        r"(?<!\*)\*([^*\n]+?)\*(?!\*)",
        lambda m: f"{note_ansi}{m.group(1)}\033[0m{base_ansi}",
        out,
    )

    # Restore protected inline code spans
    for idx, rendered in enumerate(code_slots):
        out = out.replace(f"\x00CODE{idx}\x00", rendered)

    return out


def _style_inline_markdown(line: str) -> str:
    """Apply crisp, hierarchical Markdown colors (clear heading > bold > body > subtle inline code)."""
    RESET = "\033[0m"
    is_light = get_ui_theme() == "light"
    body_ansi = "\033[38;2;39;39;42m" if is_light else "\033[38;2;203;213;225m"

    if re.match(r"^\s*>\s*\[Gemini Web:\s*invoking MCP tool\.\.\.\]\s*$", line, re.IGNORECASE):
        col = "\033[38;2;37;99;235m" if is_light else "\033[38;2;56;189;248m"
        return f"{col}  ⚙  正在调用本地 MCP 工具...{RESET}"

    # Horizontal rule
    if re.match(r"^\s*(?:[-*_]\s*){3,}$", line):
        rule_c = "\033[38;2;203;200;190m" if is_light else "\033[38;2;63;63;96m"
        return f"{rule_c}" + "─" * 56 + RESET

    # Headings (# / ## / ###): clear left accent bar + high-contrast bold + full inline code support
    hm = re.match(r"^(#{1,6})\s+(.*)$", line)
    if hm:
        lvl = len(hm.group(1))
        bar_c = "\033[38;2;37;99;235m" if is_light else "\033[38;2;56;189;248m"
        if lvl >= 3:
            bar_c = "\033[38;2;255;46;136m" if is_light else "\033[38;2;192;132;252m"
        hdr_ansi = "\033[1;38;2;17;24;39m" if is_light else "\033[1;38;2;248;250;252m"
        marker = "▌ " if lvl <= 2 else "▎ "
        body = _format_inline_spans(hm.group(2).strip(), base_ansi=hdr_ansi, is_light=is_light)
        return f"{bar_c}{marker}{RESET}{hdr_ansi}{body}{RESET}"

    # Blockquote
    qm = re.match(r"^(\s*)>\s?(.*)$", line)
    if qm:
        bar_c = "\033[38;2;161;161;170m" if is_light else "\033[38;2;100;116;139m"
        q_ansi = "\033[38;2;82;82;91m" if is_light else "\033[38;2;148;163;184m"
        body = _format_inline_spans(qm.group(2), base_ansi=q_ansi, is_light=is_light)
        return f"{qm.group(1)}{bar_c}│ {RESET}{q_ansi}{body}{RESET}"

    # Unordered bullet list (- / *)
    bm = re.match(r"^(\s*)([-*])\s+(.*)$", line)
    if bm:
        indent = bm.group(1)
        dot_c = "\033[38;2;255;46;136m" if is_light else "\033[38;2;96;165;250m"
        body = _format_inline_spans(bm.group(3), base_ansi=body_ansi, is_light=is_light)
        return f"{indent}  {dot_c}•{RESET} {body_ansi}{body}{RESET}"

    # Ordered list (1. / 2.)
    om = re.match(r"^(\s*)(\d+\.)\s+(.*)$", line)
    if om:
        indent = om.group(1)
        num_c = "\033[1;38;2;37;99;235m" if is_light else "\033[1;38;2;147;197;253m"
        body = _format_inline_spans(om.group(3), base_ansi=body_ansi, is_light=is_light)
        return f"{indent}  {num_c}{om.group(2)}{RESET} {body_ansi}{body}{RESET}"

    formatted = _format_inline_spans(line, base_ansi=body_ansi, is_light=is_light)
    return f"{body_ansi}{formatted}{RESET}"


_INLINE_CELL_TOKEN_RE = re.compile(
    r"\[([^\]]+)\]\((https?://[^)]+)\)"
    r"|`([^`]+)`"
    r"|\*\*([^*]+)\*\*"
    r"|\*([^*]+)\*"
    r"|<br\s*/?>"
)
_TABLE_SEP_CELL_RE = re.compile(r"^\s*:?-{2,}:?\s*$")


def _is_table_candidate_line(line: str) -> bool:
    s = line.strip()
    return bool(s and "|" in s)


def _split_table_row(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith(r"\|"):
        s = s[:-1]
    return [cell.strip().replace(r"\|", "|") for cell in re.split(r"(?<!\\)\|", s)]


def _is_table_separator_line(line: str) -> bool:
    s = line.strip()
    if not s or "|" not in s:
        return False
    has_outer_pipes = s.startswith("|") or s.endswith("|")
    cells = _split_table_row(s)
    if not cells or (not has_outer_pipes and len(cells) < 2):
        return False
    return all(bool(_TABLE_SEP_CELL_RE.match(c)) for c in cells)


def _parse_table_alignments(sep_line: str) -> list[str]:
    aligns: list[str] = []
    for c in _split_table_row(sep_line):
        t = c.strip()
        if t.startswith(":") and t.endswith(":"):
            aligns.append("center")
        elif t.endswith(":"):
            aligns.append("right")
        else:
            aligns.append("left")
    return aligns


def _normalize_cell_markdown(cell: str) -> str:
    """Clean up nested/auto-linked Markdown artifacts common in Gemini Web tables."""
    s = cell or ""
    # Unwrap `**[text](url)**` or `[url](url)` inside backticks
    s = re.sub(r"`\[([^\]]+)\]\((https?://[^)]+)\)`", r"[\1](\2)", s)
    # Collapse redundant [https://foo](https://foo) -> https://foo
    s = re.sub(
        r"\[([^\]]+)\]\((https?://[^)]+)\)",
        lambda m: m.group(1) if m.group(1).strip().rstrip("/") == m.group(2).strip().rstrip("/") else m.group(0),
        s,
    )
    # Unwrap bold-around-code **`foo`** or `**foo**` -> **foo** (no leaked backticks!)
    s = re.sub(r"\*\*`([^`]+)`\*\*", r"**\1**", s)
    s = re.sub(r"`\*\*([^*]+)\*\*`", r"**\1**", s)
    return s


def _inline_md_to_rich_text(cell: str, *, base_style: Optional[str] = None) -> Text:
    """Convert inline Markdown inside a table cell cleanly (Claude Code style, no loud code pills)."""
    pal = theme_colors()
    is_light = get_ui_theme() == "light"
    b_style = base_style or pal["text"]
    code_style = "#1e40af" if is_light else "#7dd3fc"
    cleaned = _normalize_cell_markdown(cell)
    txt = Text()
    pos = 0
    for m in _INLINE_CELL_TOKEN_RE.finditer(cleaned):
        if m.start() > pos:
            txt.append(cleaned[pos : m.start()], style=b_style)
        if m.group(1) is not None and m.group(2) is not None:
            txt.append(m.group(1), style=f"underline {pal['cyan']} link {m.group(2)}")
        elif m.group(3) is not None:
            txt.append(m.group(3), style=code_style)
        elif m.group(4) is not None:
            txt.append(m.group(4), style=f"bold {pal['text']}")
        elif m.group(5) is not None:
            txt.append(m.group(5), style=pal["muted"])
        else:
            txt.append("\n")
        pos = m.end()
    if pos < len(cleaned):
        txt.append(cleaned[pos:], style=b_style)
    return txt


def _render_markdown_table_ansi(table_lines: list[str], *, width: Optional[int] = None) -> list[str]:
    """Render a GFM Markdown table in clean Claude Code / Codex style: soft rounded box, subtle zebra rows, zero prison bars."""
    if len(table_lines) < 2 or not _is_table_separator_line(table_lines[1]):
        return [_style_inline_markdown(ln) for ln in table_lines]

    headers = _split_table_row(table_lines[0])
    aligns = _parse_table_alignments(table_lines[1])
    body_rows = [_split_table_row(ln) for ln in table_lines[2:] if ln.strip()]
    col_count = len(headers) if headers else max([len(aligns)] + [len(r) for r in body_rows], default=0)
    if col_count <= 0:
        return [_style_inline_markdown(ln) for ln in table_lines]

    while len(headers) < col_count:
        headers.append("")
    while len(aligns) < col_count:
        aligns.append("left")

    # Normalize each body row to exactly col_count columns (merge overflow into last column)
    norm_rows: list[list[str]] = []
    for row in body_rows:
        if len(row) > col_count:
            extra = " ".join(c for c in row[col_count - 1 :] if c)
            norm_rows.append(row[: col_count - 1] + [extra])
        else:
            norm_rows.append(row + [""] * (col_count - len(row)))
    body_rows = norm_rows

    term_w = width if width is not None else max(48, shutil.get_terminal_size((100, 24)).columns - 1)
    # Estimate natural column display widths so wide description columns get proportional room
    col_widths = [max(4, cell_len(_inline_md_to_rich_text(headers[i]).plain)) for i in range(col_count)]
    for row in body_rows:
        for i in range(min(col_count, len(row))):
            w = cell_len(_inline_md_to_rich_text(row[i]).plain)
            if w > col_widths[i]:
                col_widths[i] = w
    # Overhead: 1 left border + col_count * (2 padding + 1 right border)
    natural_total = sum(col_widths) + col_count * 3 + 1
    needs_wrap = natural_total > term_w

    is_light = get_ui_theme() == "light"
    tbl_border = "#c5c0b5" if is_light else "#3f4466"
    hdr_style = "bold #111827 on #ebe7dc" if is_light else "bold #f8fafc on #1c2138"
    row_styles = ["", "on #efece4"] if is_light else ["", "on #111426"]

    tbl = Table(
        box=box.ROUNDED,
        border_style=tbl_border,
        header_style=hdr_style,
        row_styles=row_styles,
        show_lines=False,
        padding=(0, 1),
        expand=needs_wrap,
    )
    for idx in range(col_count):
        ratio = max(1, min(4, int((col_widths[idx] ** 0.5) / 2.2))) if needs_wrap else None
        tbl.add_column(
            _inline_md_to_rich_text(headers[idx], base_style="bold #111827" if is_light else "bold #f8fafc"),
            justify=aligns[idx],  # type: ignore[arg-type]
            overflow="fold",
            ratio=ratio,
        )
    for row in body_rows:
        padded = row[:col_count] + [""] * max(0, col_count - len(row))
        tbl.add_row(*[_inline_md_to_rich_text(cell) for cell in padded])

    buf = io.StringIO()
    temp_console = Console(
        file=buf,
        force_terminal=True,
        color_system="truecolor",
        width=term_w,
        legacy_windows=False,
    )
    temp_console.print(tbl)
    return buf.getvalue().splitlines()


def _typewriter_ansi(text: str) -> None:
    """Emit styled ANSI string smoothly character-by-character without breaking ANSI escape codes."""
    if not text:
        return
    # Tokenize into ANSI escape sequences and visible characters
    tokens = re.findall(r"\033\[[0-9;]*m|.", text, flags=re.DOTALL)
    vis_count = sum(1 for t in tokens if not t.startswith("\033["))
    delay = min(0.008, 0.14 / max(1, vis_count)) if vis_count > 1 else 0.0
    for tok in tokens:
        sys.stdout.write(tok)
        if not tok.startswith("\033["):
            sys.stdout.flush()
            if delay > 0.0005:
                time.sleep(delay)
    sys.stdout.flush()


class _StreamRenderer:
    """Stateful streaming renderer: agy-style dimmed rolling single-line thinking + Markdown + One-Dark code blocks."""

    def __init__(self, *, expand_thoughts: bool = False) -> None:
        self.expand_thoughts = expand_thoughts
        self.in_thought = False
        self.thought_line_start = True
        self.thought_buf = ""
        self.thought_steps: list[str] = []
        self.thought_started_at: Optional[float] = None
        self.thought_elapsed_s: int = 0
        self.in_code = False
        self.code_lang = ""
        self.line_buf = ""
        self.table_buf: list[str] = []
        self.in_table = False

    def record_thought(self, delta: str) -> str:
        """Record incoming thought delta and return the latest deduplicated single-line step preview."""
        if self.thought_started_at is None:
            self.thought_started_at = time.monotonic()
        self.thought_buf += delta
        seen: set[str] = set()
        steps: list[str] = []
        for raw_ln in self.thought_buf.splitlines():
            ln = raw_ln.strip()
            if not ln or re.match(r"^thinking(\s+it\s+through)?\.{0,3}$", ln, re.IGNORECASE):
                continue
            if ln not in seen:
                seen.add(ln)
                steps.append(ln)
        self.thought_steps = steps
        return steps[-1] if steps else ""

    def emit_thought_expanded(self, delta: str) -> None:
        DIM_BAR = "\033[38;2;71;85;105m│ \033[0m"
        DIM_ITALIC = "\033[3;38;2;148;163;184m"
        RESET = "\033[0m"
        GEMINI_STAR = "\033[1;38;2;66;133;244m✦\033[0m"
        if not self.in_thought:
            sys.stdout.write(f"{GEMINI_STAR} \033[1;38;2;148;163;184mThinking\033[0m\n")
            sys.stdout.flush()
            self.in_thought = True
            self.thought_line_start = True
        for ch in delta:
            if self.thought_line_start:
                sys.stdout.write(DIM_BAR + DIM_ITALIC)
                self.thought_line_start = False
            sys.stdout.write(ch)
            sys.stdout.flush()
            if ch == "\n":
                sys.stdout.write(RESET)
                self.thought_line_start = True
            else:
                time.sleep(0.004)
        sys.stdout.write(RESET)
        sys.stdout.flush()

    def finalize_collapsed_thought_summary(self) -> None:
        """Print a single compact dimmed agy-style summary line once thinking finishes."""
        if not self.thought_steps or self.expand_thoughts:
            return
        if self.thought_started_at is not None and self.thought_elapsed_s == 0:
            self.thought_elapsed_s = max(1, int(time.monotonic() - self.thought_started_at))
        n = len(self.thought_steps)
        star = "\033[38;2;96;165;250m✦\033[0m"
        sys.stdout.write(
            f"{star} \033[3;38;2;100;116;139mThought for {self.thought_elapsed_s}s · {n} steps "
            f"({t('cli.trace.hint_expand')})\033[0m\n\n"
        )
        sys.stdout.flush()

    def _finish_thought_if_open(self) -> None:
        if self.in_thought:
            if not self.thought_line_start:
                sys.stdout.write("\033[0m\n")
            sys.stdout.write("\n")
            sys.stdout.flush()
            self.in_thought = False
            self.thought_line_start = True

    def _flush_table_buf(self) -> None:
        if not self.table_buf:
            return
        buffered = self.table_buf
        was_table = self.in_table
        self.table_buf = []
        self.in_table = False
        if was_table and len(buffered) >= 2:
            for rendered in _render_markdown_table_ansi(buffered):
                sys.stdout.write(rendered + "\n")
            sys.stdout.flush()
        else:
            for ln in buffered:
                _typewriter_ansi(_style_inline_markdown(ln) + "\n")

    def _emit_complete_line(self, line: str) -> None:
        stripped = line.strip()
        if stripped.startswith("```"):
            self._flush_table_buf()
            if not self.in_code:
                self.in_code = True
                self.code_lang = stripped[3:].strip()
                label = self.code_lang or "code"
                bar = "─" * max(8, 36 - len(label))
                sys.stdout.write(f"\033[38;2;71;85;105m╭─ \033[38;2;125;211;252m{label}\033[38;2;71;85;105m {bar}\033[0m\n")
                sys.stdout.flush()
            else:
                self.in_code = False
                self.code_lang = ""
                sys.stdout.write("\033[38;2;71;85;105m╰" + "─" * 40 + "\033[0m\n")
                sys.stdout.flush()
            return

        if self.in_code:
            sys.stdout.write(_highlight_code_line(line, self.code_lang))
            sys.stdout.flush()
            return

        if self.in_table:
            if _is_table_candidate_line(line):
                self.table_buf.append(line)
                return
            self._flush_table_buf()

        if self.table_buf:
            if _is_table_separator_line(line):
                self.table_buf.append(line)
                self.in_table = True
                return
            self._flush_table_buf()

        if _is_table_candidate_line(line):
            self.table_buf.append(line)
            return

        _typewriter_ansi(_style_inline_markdown(line) + "\n")

    def emit_answer(self, delta: str) -> None:
        self._finish_thought_if_open()
        self.line_buf += delta
        while "\n" in self.line_buf:
            line, self.line_buf = self.line_buf.split("\n", 1)
            self._emit_complete_line(line)

    def flush(self) -> None:
        if self.line_buf:
            trailing = self.line_buf
            self.line_buf = ""
            if self.in_code:
                sys.stdout.write(_highlight_code_line(trailing, self.code_lang))
                sys.stdout.write("\033[38;2;71;85;105m╰" + "─" * 40 + "\033[0m\n")
                self.in_code = False
            else:
                self._emit_complete_line(trailing)
            sys.stdout.flush()
        self._flush_table_buf()
        if self.in_thought:
            self._finish_thought_if_open()


_ANSI_STRIP_RE = re.compile(r"\033\[[0-9;]*m|\033\]8;[^\033\x07]*(?:\033\\|\x07)")


def _visual_rows_for_line(line: str, cols: int) -> int:
    """Calculate exact terminal rows occupied by a single line using Unicode cell width (CJK/Emoji/ANSI-safe)."""
    plain = _ANSI_STRIP_RE.sub("", line)
    if not plain:
        return 1
    w = cell_len(plain)
    return max(1, (w + max(1, cols) - 1) // max(1, cols))


def _render_answer_lines_ansi(answer_md: str) -> list[str]:
    """Convert stored Markdown answer into styled ANSI lines (without trailing newlines)."""
    out: list[str] = []
    in_code = False
    code_lang = ""
    table_buf: list[str] = []
    in_table = False

    def flush_table() -> None:
        nonlocal table_buf, in_table
        if not table_buf:
            return
        if in_table and len(table_buf) >= 2:
            out.extend(_render_markdown_table_ansi(table_buf))
        else:
            for ln in table_buf:
                out.append(_style_inline_markdown(ln))
        table_buf = []
        in_table = False

    for line in answer_md.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            flush_table()
            if not in_code:
                in_code = True
                code_lang = stripped[3:].strip()
                label = code_lang or "code"
                bar = "─" * max(8, 36 - len(label))
                out.append(f"\033[38;2;71;85;105m╭─ \033[38;2;125;211;252m{label}\033[38;2;71;85;105m {bar}\033[0m")
            else:
                in_code = False
                code_lang = ""
                out.append("\033[38;2;71;85;105m╰" + "─" * 40 + "\033[0m")
            continue
        if in_code:
            out.append(_highlight_code_line(line, code_lang).rstrip("\r\n"))
            continue
        if in_table:
            if _is_table_candidate_line(line):
                table_buf.append(line)
                continue
            flush_table()
        if table_buf:
            if _is_table_separator_line(line):
                table_buf.append(line)
                in_table = True
                continue
            flush_table()
        if _is_table_candidate_line(line):
            table_buf.append(line)
            continue
        out.append(_style_inline_markdown(line))
    flush_table()
    if in_code:
        out.append("\033[38;2;71;85;105m╰" + "─" * 40 + "\033[0m")
    return out


class _COORD(ctypes.Structure):
    _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]


class _SMALL_RECT(ctypes.Structure):
    _fields_ = [
        ("Left", ctypes.c_short),
        ("Top", ctypes.c_short),
        ("Right", ctypes.c_short),
        ("Bottom", ctypes.c_short),
    ]


class _CONSOLE_SCREEN_BUFFER_INFO(ctypes.Structure):
    _fields_ = [
        ("dwSize", _COORD),
        ("dwCursorPosition", _COORD),
        ("wAttributes", ctypes.c_ushort),
        ("srWindow", _SMALL_RECT),
        ("dwMaximumWindowSize", _COORD),
    ]


def _get_console_cursor_info() -> Optional[Tuple[int, int, int]]:
    """Return exact (cursor_y, window_top, window_bottom) from Win32 Console API, or None."""
    if os.name != "nt":
        return None
    try:
        STD_OUTPUT_HANDLE = -11
        h = ctypes.windll.kernel32.GetStdHandle(STD_OUTPUT_HANDLE)
        csbi = _CONSOLE_SCREEN_BUFFER_INFO()
        if ctypes.windll.kernel32.GetConsoleScreenBufferInfo(h, ctypes.byref(csbi)):
            return (
                int(csbi.dwCursorPosition.Y),
                int(csbi.srWindow.Top),
                int(csbi.srWindow.Bottom),
            )
    except Exception:
        pass
    return None


def toggle_trace_inplace_exact(console: Console, last_turn: Dict[str, Any], turn_history: list[Dict[str, Any]]) -> None:
    """Expand/collapse thinking trajectory IN-PLACE downward from the exact Win32 cursor row of `✦ Thought...`."""
    steps = last_turn.get("steps") or []
    if not steps:
        console.print(t("cli.trace.none_expandable"))
        return

    thought_y = last_turn.get("thought_y")
    info = _get_console_cursor_info()
    if thought_y is None or info is None:
        show_trace_overlay(turn_history)
        return

    y_now, win_top, _ = info
    delta_up = y_now - int(thought_y)
    # Only rewrite in-place if `✦ Thought...` is still inside the visible window above current cursor
    if delta_up <= 0 or int(thought_y) < win_top:
        show_trace_overlay(turn_history)
        return

    cols, _ = shutil.get_terminal_size((100, 30))
    new_expanded = not bool(last_turn.get("expanded"))
    elapsed_s = int(last_turn.get("elapsed_s") or 1)
    hint = t("cli.trace.hint_collapse") if new_expanded else t("cli.trace.hint_expand")
    star = "\033[38;2;96;165;250m✦\033[0m"

    lines: list[str] = [
        f"{star} \033[3;38;2;100;116;139mThought for {elapsed_s}s · {len(steps)} steps ({hint})\033[0m"
    ]
    if new_expanded:
        for s in steps:
            lines.append(f"\033[38;2;71;85;105m  │ \033[3;38;2;148;163;184m{s}\033[0m")
    lines.append("")
    lines.extend(_render_answer_lines_ansi(str(last_turn.get("answer") or "")))
    lines.append("")
    lines.append("\033[38;2;51;65;85m" + "─" * cols + "\033[0m")

    # Move cursor to the EXACT row of `✦ Thought...`, erase below, and expand DOWNWARD (banner & question untouched!)
    sys.stdout.write(f"\033[{delta_up}A\r\033[J")
    sys.stdout.flush()
    new_info = _get_console_cursor_info()
    if new_info is not None:
        last_turn["thought_y"] = new_info[0]
    last_turn["expanded"] = new_expanded
    sys.stdout.write("\n".join(lines) + "\n")
    sys.stdout.flush()


def _parse_posix_trace_key(
    fd: int,
    *,
    read_fn=os.read,
    select_fn=select.select,
    esc_timeout_s: float = 0.05,
) -> str:
    """Read a single key or ANSI escape sequence from a raw POSIX tty fd.

    Returns one of: 'prev', 'next', 'exit', 'noop'.
    """
    first = read_fn(fd, 1)
    if not first:
        return "exit"
    if first in (b"\x14", b"\r", b"\n", b"q", b"Q", b" "):
        return "exit"
    if first == b"\x1b":
        ready, _, _ = select_fn([fd], [], [], esc_timeout_s)
        if not ready:
            return "exit"  # Standalone Esc
        second = read_fn(fd, 1)
        if second in (b"[", b"O"):
            ready2, _, _ = select_fn([fd], [], [], esc_timeout_s)
            if not ready2:
                return "noop"
            third = read_fn(fd, 1)
            seq = first + second + third
            if seq in (b"\x1b[D", b"\x1b[A", b"\x1bOD", b"\x1bOA"):
                return "prev"
            if seq in (b"\x1b[C", b"\x1b[B", b"\x1bOC", b"\x1bOB"):
                return "next"
        return "noop"
    return "noop"


def show_trace_overlay(turn_history: list[Dict[str, Any]], start_idx: Optional[int] = None) -> None:
    """Interactive multi-turn Thinking Trajectory viewer in VT100 Alt-Screen:
    zero banner overwrite, zero scrollback duplication, zero viewport jump.
    Use Left/Right arrows to switch between Turn #1, #2, ..., and Esc/Ctrl+T/q to return.
    """
    valid = [t for t in turn_history if t.get("steps")]
    if not valid:
        return
    pos = (len(valid) - 1) if start_idx is None else max(0, min(len(valid) - 1, start_idx))

    posix_fd: Optional[int] = None
    posix_old_attrs: Any = None
    if os.name != "nt":
        import termios
        import tty

        try:
            posix_fd = sys.stdin.fileno()
            posix_old_attrs = termios.tcgetattr(posix_fd)
            tty.setraw(posix_fd)
        except Exception:
            posix_fd = None
            posix_old_attrs = None

    sys.stdout.write("\033[?1049h")
    sys.stdout.flush()
    try:
        while True:
            turn = valid[pos]
            steps = turn.get("steps") or []
            elapsed_s = int(turn.get("elapsed_s") or 1)
            prompt = str(turn.get("prompt") or "")
            turn_no = int(turn.get("turn_no") or (pos + 1))

            sys.stdout.write("\033[H\033[2J")
            nav_hint = t("cli.trace.overlay_nav", pos=pos + 1, total=len(valid)) if len(valid) > 1 else ""
            sys.stdout.write(
                f"\033[1;38;2;66;133;244m✦\033[0m \033[1;38;2;226;232;240m{t('cli.trace.overlay_title', turn_no=turn_no)}\033[0m "
                f"\033[38;2;148;163;184m({elapsed_s}s · {len(steps)} steps){nav_hint}\033[0m\r\n"
            )
            if prompt:
                sys.stdout.write(f"\033[38;2;96;165;250m❯ \033[38;2;226;232;240m{prompt}\033[0m\r\n")
            sys.stdout.write("\033[38;2;51;65;85m" + "─" * 64 + "\033[0m\r\n\r\n")
            for idx, s in enumerate(steps, start=1):
                sys.stdout.write(f"\033[38;2;71;85;105m  {idx:>2}. │ \033[3;38;2;203;213;225m{s}\033[0m\r\n")
            sys.stdout.write(
                f"\r\n\033[38;2;100;116;139m{t('cli.trace.overlay_footer')}\033[0m"
            )
            sys.stdout.flush()

            if os.name == "nt":
                import msvcrt
                ch = msvcrt.getwch()
                if ch in ("\x00", "\xe0"):
                    ext_ch = msvcrt.getwch()
                    if ext_ch in ("K", "H"):  # Left / Up
                        pos = (pos - 1) % len(valid)
                        continue
                    if ext_ch in ("M", "P"):  # Right / Down
                        pos = (pos + 1) % len(valid)
                        continue
                    continue
                if ch in ("\x14", "\x1b", "\r", "\n", "q", "Q", " "):
                    break
            else:
                if posix_fd is None:
                    break
                action = _parse_posix_trace_key(posix_fd)
                if action == "prev":
                    pos = (pos - 1) % len(valid)
                    continue
                if action == "next":
                    pos = (pos + 1) % len(valid)
                    continue
                if action == "exit":
                    break
    except Exception:
        pass
    finally:
        if posix_fd is not None and posix_old_attrs is not None:
            try:
                import termios
                termios.tcsetattr(posix_fd, termios.TCSADRAIN, posix_old_attrs)
            except Exception:
                pass
        sys.stdout.write("\033[?1049l")
        sys.stdout.flush()


def print_full_trace(console: Console, steps: list[str], elapsed_s: int) -> None:
    """Expand and display the complete thinking trajectory of the latest turn."""
    if not steps:
        console.print(t("cli.trace.none_session"))
        return
    star = Text("✦ ", style="bold #4285f4")
    hdr = Text.assemble(star, (f"Thinking Trajectory ({elapsed_s}s · {len(steps)} steps)", "bold #94a3b8"))
    console.print()
    console.print(hdr)
    for step in steps:
        console.print(Text.assemble(("│ ", "#475569"), (step, "italic #94a3b8")))
    console.print()


def _truncate_for_cols(text: str, max_cols: int) -> str:
    """Truncate text cleanly by Unicode terminal cell width (CJK/Emoji-safe) so rolling line never wraps."""
    if max_cols <= 1:
        return "…" if text else ""
    if cell_len(text) <= max_cols:
        return text
    width = 0
    out = []
    for ch in text:
        cw = get_character_cell_size(ch)
        if width + cw > max_cols - 1:
            out.append("…")
            break
        out.append(ch)
        width += cw
    return "".join(out)


def _render_ansi_status_bar(st: Optional[Dict[str, Any]], *, busy: bool = True) -> str:
    """Render a clean transparent-background single-row status bar pinned while streaming."""
    RESET = "\033[0m"
    if not st or not st.get("ok"):
        return f"\033[1;38;2;248;113;113m  {t('cli.status.offline_ansi')}\033[K{RESET}"

    ext = st.get("extension") or {}
    connected = bool(st.get("extension_connected"))
    sess = st.get("session") or {}
    off = (st.get("usage") or {}).get("official") or {}

    parts: list[str] = []
    if not connected:
        parts.append(f"\033[38;2;248;113;113m{t('cli.status.ext_disconnected')}")
    elif busy or sess.get("busy"):
        parts.append(f"\033[38;2;251;191;36m{t('cli.status.generating')}")
    else:
        parts.append(f"\033[38;2;74;222;128m{t('cli.status.connected')}")

    model = ext.get("active_model") or "Web"
    think = f" · {ext['thinking_level']}" if ext.get("thinking_level") else ""
    default_mode = str(((st or {}).get("config") or {}).get("gemini_mode") or "chat").title()
    mode = ext.get("chat_mode") or default_mode
    parts.append(f"\033[1;38;2;196;181;253m{model}\033[0m\033[38;2;148;163;184m{think} · {mode}")

    turns = int(sess.get("turn_count") or 0)
    est_tok = int(sess.get("est_total_tokens") or 0)
    hard_tok = max(1, int(sess.get("hard_warn_tokens") or 250000))
    ctx_pct = min(100, round(est_tok / hard_tok * 100))
    parts.append(f"\033[38;2;125;211;252m{t('cli.status.context', turns=turns, pct=ctx_pct)}")

    cur_pct = off.get("currentPct")
    if isinstance(cur_pct, (int, float)):
        cur_rem = max(0, int(100 - cur_pct))
        parts.append(f"\033[38;2;74;222;128m{t('cli.status.quota_cur', pct=cur_rem)}")

    lsm_badge = _read_solo_lsm_badge()
    if lsm_badge:
        parts.append(f"\033[38;2;56;189;248m{lsm_badge}")

    sep = "\033[0m\033[38;2;71;85;105m  ·  "
    return "  " + sep.join(parts) + f"\033[0m\033[38;2;100;116;139m   (/help)\033[K{RESET}"


def stream_rich(
    console: Console,
    client: httpx.Client,
    base_url: str,
    token: str,
    prompt: str,
    *,
    trace_mode: str = "collapsed",
    last_trace_store: Optional[Dict[str, Any]] = None,
    state_cache: Optional[Dict[str, Any]] = None,
) -> int:
    """True zero-flicker streaming with Gemini ✦ rolling single-line thinking (agy style), pinned bottom bar, and One-Dark code highlighting."""
    url = f"{base_url}/v1beta/models/gemini-web:streamGenerateContent?alt=sse"
    headers = {"x-goog-api-key": token, "Content-Type": "application/json"}
    payload = {"contents": [{"role": "user", "parts": [{"text": prompt}]}]}

    expand_thoughts = trace_mode == "expanded"
    hide_thoughts = trace_mode == "hidden"
    renderer = _StreamRenderer(expand_thoughts=expand_thoughts)
    answer_chunks: list[str] = []
    has_answer = False
    has_output = False
    spinner_lock = threading.Lock()
    spinner_stop = threading.Event()
    spinner_active = True
    started_at = time.monotonic()
    rolling_step = ""

    def _pin_status_bar(busy: bool = True) -> None:
        _, rows = shutil.get_terminal_size((100, 30))
        if rows < 6:
            return
        st = (state_cache or {}).get("data")
        bar = _render_ansi_status_bar(st, busy=busy)
        # Save cursor -> set scroll region above last row -> draw pinned bar on last row -> restore cursor
        sys.stdout.write(f"\0337\033[1;{rows - 1}r\033[{rows};1H{bar}\0338")
        sys.stdout.flush()

    def _unpin_status_bar() -> None:
        sys.stdout.write("\0337\033[r\0338")
        sys.stdout.flush()

    spinner_lines = 1

    def _spin_loop() -> None:
        nonlocal spinner_lines
        stars = [
            "\033[1;38;2;66;133;244m✦\033[0m",   # Gemini Blue
            "\033[1;38;2;155;114;203m✧\033[0m",  # Gemini Purple
            "\033[1;38;2;217;101;112m✦\033[0m",  # Gemini Coral
            "\033[1;38;2;56;189;248m✧\033[0m",   # Gemini Cyan
        ]
        idx = 0
        while not spinner_stop.is_set():
            elapsed = int(time.monotonic() - started_at)
            cols, rows = shutil.get_terminal_size((100, 30))
            with spinner_lock:
                if spinner_active:
                    prefix = f"Thinking ({elapsed}s)" if elapsed >= 1 else "Thinking..."
                    header = f"{stars[idx % len(stars)]} \033[3;38;2;100;116;139m{prefix}\033[0m"
                    if rolling_step:
                        avail = max(16, cols - 6)
                        preview = _truncate_for_cols(rolling_step, avail)
                        sub = f"\033[38;2;71;85;105m  │ \033[3;38;2;100;116;139m{preview}\033[0m"
                        if spinner_lines == 2:
                            sys.stdout.write(f"\033[1A\r\033[2K{header}\n\r\033[2K{sub}")
                        else:
                            sys.stdout.write(f"\r\033[2K{header}\n\r\033[2K{sub}")
                            spinner_lines = 2
                    else:
                        if spinner_lines == 2:
                            sys.stdout.write(f"\r\033[2K\033[1A\r\033[2K{header}")
                            spinner_lines = 1
                        else:
                            sys.stdout.write(f"\r\033[2K{header}")
                    if idx % 10 == 0 and rows >= 6:
                        bar = _render_ansi_status_bar((state_cache or {}).get("data"), busy=True)
                        sys.stdout.write(f"\0337\033[{rows};1H{bar}\0338")
                    sys.stdout.flush()
            idx += 1
            spinner_stop.wait(0.16)

    spin_thread = threading.Thread(target=_spin_loop, daemon=True)

    def clear_spinner() -> None:
        nonlocal spinner_active, spinner_lines
        spinner_stop.set()
        with spinner_lock:
            if spinner_active:
                if spinner_lines == 2:
                    sys.stdout.write("\r\033[2K\033[1A\r\033[2K")
                else:
                    sys.stdout.write("\r\033[2K")
                sys.stdout.flush()
                spinner_active = False
                spinner_lines = 1

    try:
        _pin_status_bar(busy=True)
        spin_thread.start()

        with client.stream("POST", url, headers=headers, json=payload, timeout=None) as resp:
            if resp.status_code != 200:
                clear_spinner()
                err_body = resp.read().decode("utf-8", errors="replace")
                console.print(f"[bold #ef4444]HTTP {resp.status_code}:[/] {err_body}")
                return 1

            buf = ""
            decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
            for chunk_bytes in resp.iter_bytes(chunk_size=128):
                if not chunk_bytes:
                    continue
                buf += decoder.decode(chunk_bytes, final=False)
                while "\n" in buf:
                    line, buf = buf.split("\n", 1)
                    line = line.strip()
                    if not line or not line.startswith("data: "):
                        continue
                    try:
                        frame = json.loads(line[6:])
                    except Exception:
                        continue
                    for cand in frame.get("candidates") or []:
                        for part in (cand.get("content") or {}).get("parts") or []:
                            txt = part.get("text")
                            if not txt:
                                continue
                            has_output = True
                            if part.get("thought"):
                                latest = renderer.record_thought(txt)
                                if hide_thoughts:
                                    continue
                                if expand_thoughts:
                                    clear_spinner()
                                    renderer.emit_thought_expanded(txt)
                                else:
                                    with spinner_lock:
                                        if latest:
                                            rolling_step = latest
                            else:
                                if not has_answer:
                                    clear_spinner()
                                    if not hide_thoughts:
                                        cinfo = _get_console_cursor_info()
                                        if last_trace_store is not None and cinfo is not None:
                                            last_trace_store["thought_y"] = cinfo[0]
                                        renderer.finalize_collapsed_thought_summary()
                                    has_answer = True
                                answer_chunks.append(txt)
                                renderer.emit_answer(txt)
            buf += decoder.decode(b"", final=True)

        clear_spinner()
        if not has_answer and renderer.thought_steps and not expand_thoughts and not hide_thoughts:
            cinfo = _get_console_cursor_info()
            if last_trace_store is not None and cinfo is not None:
                last_trace_store["thought_y"] = cinfo[0]
            renderer.finalize_collapsed_thought_summary()
        renderer.flush()
        if last_trace_store is not None:
            elapsed_t = renderer.thought_elapsed_s or max(1, int(time.monotonic() - started_at))
            ans_md = "".join(answer_chunks)
            last_trace_store["prompt"] = prompt
            last_trace_store["answer"] = ans_md
            last_trace_store["expanded"] = expand_thoughts
            if renderer.thought_steps:
                last_trace_store["steps"] = list(renderer.thought_steps)
                last_trace_store["elapsed_s"] = elapsed_t
                cols, _ = shutil.get_terminal_size((100, 30))
                if hide_thoughts:
                    last_trace_store["block_rows"] = 0
                else:
                    # Exact visual rows from `✦ Thought...` through answer + trailing blank + next Rule line
                    hint = t("cli.trace.hint_expand")
                    hdr_line = f"✦ Thought for {elapsed_t}s · {len(renderer.thought_steps)} steps ({hint})"
                    blk: list[str] = [hdr_line]
                    if expand_thoughts:
                        for s in renderer.thought_steps:
                            blk.append(f"  │ {s}")
                    blk.append("")
                    blk.extend(_render_answer_lines_ansi(ans_md))
                    blk.append("")
                    blk.append("─" * cols)
                    last_trace_store["block_rows"] = sum(_visual_rows_for_line(ln, cols) for ln in blk)
            else:
                last_trace_store["steps"] = []
                last_trace_store["elapsed_s"] = 0
                last_trace_store["block_rows"] = 0
        if not has_output:
            console.print("[#64748b](empty response)[/]")
        return 0
    except KeyboardInterrupt:
        clear_spinner()
        renderer.flush()
        try:
            client.post(f"{base_url}/api/turn/stop", timeout=3.0)
        except Exception:
            pass
        console.print(t("cli.stream.aborted"))
        return 130
    except Exception as exc:
        clear_spinner()
        renderer.flush()
        console.print(f"\n[bold #ef4444]Bridge connection error:[/] {exc}")
        return 1
    finally:
        _unpin_status_bar()


_SHUTDOWN_DONE = False
_CTRL_HANDLER_REF = None


def shutdown_all_processes() -> None:
    """Stop bridge daemon and dedicated Gemini browser processes when CLI exits or window closes."""
    global _SHUTDOWN_DONE
    if _SHUTDOWN_DONE:
        return
    _SHUTDOWN_DONE = True
    if sys.platform == "darwin":
        stop_script = PROJECT_ROOT / "scripts" / "mac" / "stop-all.sh"
        if not stop_script.exists():
            return
        try:
            subprocess.run(
                ["bash", str(stop_script)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=6,
            )
        except Exception:
            pass
        return

    if sys.platform.startswith("linux"):
        stop_script = PROJECT_ROOT / "scripts" / "linux" / "stop-all.sh"
        if not stop_script.exists():
            return
        try:
            subprocess.run(
                ["bash", str(stop_script)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=6,
            )
        except Exception:
            pass
        return

    stop_script = PROJECT_ROOT / "scripts" / "Stop-All.ps1"
    if not stop_script.exists():
        return
    try:
        kwargs: Dict[str, Any] = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "timeout": 6,
        }
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(stop_script)],
            **kwargs,
        )
    except Exception:
        pass


def install_close_hook() -> None:
    """Ensure closing the terminal window (Win32 close event or POSIX SIGHUP/SIGTERM) stops background processes."""
    global _CTRL_HANDLER_REF
    atexit.register(shutdown_all_processes)
    if os.name == "nt":
        try:
            HandlerRoutine = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_uint)

            def _handler(ctrl_type: int) -> bool:
                # 2=CTRL_CLOSE_EVENT, 5=CTRL_LOGOFF_EVENT, 6=CTRL_SHUTDOWN_EVENT
                if ctrl_type in (2, 5, 6):
                    shutdown_all_processes()
                    return False
                return False

            _CTRL_HANDLER_REF = HandlerRoutine(_handler)
            ctypes.windll.kernel32.SetConsoleCtrlHandler(_CTRL_HANDLER_REF, True)
        except Exception:
            pass
        return

    def _posix_signal_handler(signum: int, _frame: Any) -> None:
        shutdown_all_processes()
        raise SystemExit(0)

    for sig_name in ("SIGHUP", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _posix_signal_handler)
            except Exception:
                pass


# Backward-compatible alias
install_windows_close_hook = install_close_hook


def launch_companion_ui(console: Console, base_url: Optional[str] = None) -> None:
    resolved_url = base_url or load_connection()[0]
    if sys.platform == "darwin":
        script = PROJECT_ROOT / "scripts" / "mac" / "open-companion.sh"
        try:
            if script.exists():
                subprocess.Popen(
                    ["bash", str(script)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            else:
                subprocess.Popen(
                    ["open", resolved_url],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            console.print(t("cli.ui.opened", url=resolved_url))
        except Exception as exc:
            console.print(t("cli.ui.failed", exc=exc))
        return

    if sys.platform.startswith("linux"):
        script = PROJECT_ROOT / "scripts" / "linux" / "open-companion.sh"
        try:
            if script.exists():
                subprocess.Popen(
                    ["bash", str(script)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            else:
                subprocess.Popen(
                    ["xdg-open", resolved_url],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            console.print(t("cli.ui.opened", url=resolved_url))
        except Exception as exc:
            console.print(t("cli.ui.failed_manual", exc=exc, url=resolved_url))
        return

    if os.name != "nt":
        try:
            subprocess.Popen(
                ["xdg-open", resolved_url],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            console.print(t("cli.ui.opened", url=resolved_url))
        except Exception as exc:
            console.print(t("cli.ui.failed_manual", exc=exc, url=resolved_url))
        return

    script = PROJECT_ROOT / "scripts" / "Open-Companion.ps1"
    if not script.exists():
        console.print(t("cli.ui.missing_ps1"))
        return
    try:
        kwargs: Dict[str, Any] = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        else:
            kwargs["start_new_session"] = True
        subprocess.Popen(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
            **kwargs,
        )
        console.print(t("cli.ui.opened", url=resolved_url))
    except Exception as exc:
        console.print(t("cli.ui.failed", exc=exc))


def relaunch_browser_window(console: Console, client: httpx.Client, base_url: str) -> None:
    """Relaunch the dedicated Gemini browser window if it was accidentally closed."""
    if os.name == "nt":
        script = PROJECT_ROOT / "scripts" / "Start-Engine.ps1"
        if not script.exists():
            console.print(f"[#ef4444]Missing {script}[/]")
            return
        cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)]
        kwargs: Dict[str, Any] = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0),
        }
    elif sys.platform == "darwin":
        script = PROJECT_ROOT / "scripts" / "mac" / "start-engine.sh"
        cmd = ["bash", str(script)]
        kwargs = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "start_new_session": True}
    else:
        script = PROJECT_ROOT / "scripts" / "linux" / "start-engine.sh"
        cmd = ["bash", str(script)]
        kwargs = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "start_new_session": True}

    console.print("[#60a5fa]正在重新拉起独立 Gemini 浏览器窗口并等待扩展重连...[/]")
    try:
        subprocess.Popen(cmd, cwd=str(PROJECT_ROOT), **kwargs)
    except Exception as exc:
        console.print(f"[#ef4444]重启浏览器失败: {exc}[/]")
        return

    for _ in range(24):
        time.sleep(0.5)
        st = fetch_state(client, base_url)
        if st and st.get("extension_connected"):
            console.print("[#22c55e]已重新启动独立 Gemini 浏览器窗口，扩展已重新连接！(需要隐藏时请输入 /browser hide)[/]")
            return
    console.print("[#eab308]浏览器已拉起，但扩展暂未上报连接。请确认页面已加载 https://gemini.google.com/app 后再试 /status。[/]")


def toggle_browser_window(console: Console, client: httpx.Client, base_url: str, action: str = "toggle") -> None:
    if action in {"start", "open", "relaunch", "restart"}:
        relaunch_browser_window(console, client, base_url)
        return
    try:
        r = client.post(f"{base_url}/api/browser/visibility", json={"action": action}, timeout=12.0)
        data = r.json() if r.status_code == 200 else {}
        if data.get("ok"):
            if data.get("hidden") is True:
                console.print(t("cli.browser.hidden"))
            else:
                console.print(t("cli.browser.shown"))
        else:
            if action in {"show", "toggle"}:
                console.print("[#eab308]未检测到运行中的独立浏览器窗口，自动为你重新拉起...[/]")
                relaunch_browser_window(console, client, base_url)
                return
            err = str(data.get("error") or "").strip()
            if err:
                console.print(f"[#eab308]{err}[/]")
            else:
                console.print(t("cli.browser.not_found"))
    except Exception as exc:
        console.print(t("cli.browser.failed", exc=exc))


def _is_shift_pressed_win32() -> bool:
    """Return True if Shift is currently held on Windows (enables Shift+Enter newline in terminals)."""
    if sys.platform != "win32":
        return False
    try:
        return bool(ctypes.windll.user32.GetAsyncKeyState(0x10) & 0x8000)
    except Exception:
        return False


def run_tui(client: httpx.Client, base_url: str, token: str) -> int:
    install_windows_close_hook()
    console = Console()
    sys.stdout.write("\033[3J\033[2J\033[H")
    sys.stdout.flush()
    HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)

    state_cache: Dict[str, Any] = {"data": fetch_state(client, base_url), "ts": time.monotonic()}
    last_trace: Dict[str, Any] = {"steps": [], "elapsed_s": 0}
    turn_history: list[Dict[str, Any]] = []
    trace_mode = "collapsed"  # collapsed (agy rolling) | expanded | hidden
    _cfg = (state_cache["data"] or {}).get("config") if isinstance(state_cache["data"], dict) else None
    if _cfg:
        set_language(get_language(_cfg))
    print_banner(console, base_url, state_cache["data"])
    start_background_update_check(PROJECT_ROOT, current_version=CLI_VERSION, config=_cfg)

    pt_style = PTStyle.from_dict(
        {
            "prompt": "bold #cbd5e1",
            "bottom-toolbar": "noreverse #94a3b8",
            "bottom-toolbar.text": "noreverse #94a3b8",
            "completion-menu.completion": "noreverse bg:#1e222a #e2e8f0",
            "completion-menu.completion.current": "noreverse bg:#2563eb #ffffff bold",
            "completion-menu.meta.completion": "noreverse bg:#181b22 #94a3b8",
            "completion-menu.meta.completion.current": "noreverse bg:#1d4ed8 #e2e8f0",
        }
    )

    kb = KeyBindings()

    @kb.add("enter")
    def _accept(event) -> None:
        buf = event.current_buffer
        if _is_shift_pressed_win32():
            buf.insert_text("\n")
            return
        if buf.complete_state and buf.complete_state.completions:
            comp = buf.complete_state.current_completion or buf.complete_state.completions[0]
            before_text = buf.text
            buf.apply_completion(comp)
            if buf.text != before_text:
                if buf.text.strip().lower() in SLASH_SUBCOMMANDS or buf.text.strip().lower() in {"/model", "/cd", "/resume", "/review"}:
                    if not buf.text.endswith(" "):
                        buf.insert_text(" ")
                        buf.start_completion(select_first=False)
                return
            buf.cancel_completion()
        buf.validate_and_handle()

    @kb.add("escape", "enter")
    @kb.add("c-j")
    @kb.add("escape", "[", "1", "3", ";", "2", "u")  # CSI-u Shift+Enter (modern terminals)
    def _newline(event) -> None:
        event.current_buffer.insert_text("\n")

    @kb.add("c-t", eager=True)
    def _open_trace_overlay(event) -> None:
        if not any(t.get("steps") for t in turn_history):
            run_in_terminal(lambda: console.print(t("cli.trace.none_viewable")))
            return
        run_in_terminal(lambda: show_trace_overlay(turn_history))

    @kb.add("f2", eager=True)
    @kb.add("c-o", eager=True)
    @kb.add("escape", "t", eager=True)
    def _cycle_trace_mode(event) -> None:
        nonlocal trace_mode
        order = ["collapsed", "hidden", "expanded"]
        trace_mode = order[(order.index(trace_mode) + 1) % len(order)]
        labels = {
            "collapsed": t("cli.trace.mode_collapsed_f2"),
            "hidden": t("cli.trace.mode_hidden_f2"),
            "expanded": t("cli.trace.mode_expanded_f2"),
        }
        msg = labels[trace_mode]
        run_in_terminal(lambda: console.print(msg))

    reserved_cmds = tuple(c.split(" ", 1)[0] for c, _ in get_slash_commands())
    feature_router = FeatureRouter(
        project_root=PROJECT_ROOT,
        cwd=Path.cwd(),
        reserved_commands=reserved_cmds,
    )

    def _send_turn(prompt_text: str) -> Tuple[int, str]:
        prepared = feature_router.preprocess_prompt(prompt_text, console)
        console.print()
        rc = stream_rich(
            console,
            client,
            base_url,
            token,
            prepared,
            trace_mode=trace_mode,
            last_trace_store=last_trace,
            state_cache=state_cache,
        )
        if last_trace.get("steps"):
            turn_history.append(
                {
                    "turn_no": len(turn_history) + 1,
                    "prompt": last_trace.get("prompt") or prepared,
                    "steps": list(last_trace["steps"]),
                    "elapsed_s": int(last_trace.get("elapsed_s") or 1),
                }
            )
        console.print()
        state_cache["ts"] = 0.0
        return rc, str(last_trace.get("answer") or "")

    session: PromptSession[str] = PromptSession(
        history=FileHistory(str(HISTORY_PATH)),
        completer=SlashCompleter(extra_provider=feature_router.extra_slash_entries),
        complete_while_typing=True,
        reserve_space_for_menu=10,
        style=pt_style,
        key_bindings=kb,
        bottom_toolbar=lambda: build_bottom_toolbar(state_cache, client, base_url),
        refresh_interval=2.0,
    )

    while True:
        console.print(Rule(style="#3f4654"))
        try:
            user_in = session.prompt([("class:prompt", "❯ ")]).strip()
        except KeyboardInterrupt:
            continue
        except EOFError:
            console.print("[#64748b]Bye![/]")
            return 0

        if not user_in:
            continue
        low = user_in.lower()
        if low in {"/exit", "/quit", "exit", "quit"}:
            console.print(t("cli.exit.stopping"))
            shutdown_all_processes()
            return 0
        if low in {"/ui", "/panel", "/companion"}:
            launch_companion_ui(console)
            continue
        if low == "/lang" or low.startswith("/lang "):
            arg = low.split(" ", 1)[1].strip() if " " in low else ""
            avail = ", ".join(available_languages())
            if not arg:
                console.print(t("cli.lang.current", lang=get_language(), available=avail))
            elif arg in available_languages():
                new_lang = set_language(arg)
                console.print(t("cli.lang.switched", lang=new_lang))
            else:
                console.print(t("cli.lang.unsupported", lang=arg, available=avail))
            continue
        if low == "/trace" or low.startswith("/trace "):
            arg = low.split(" ", 1)[1].strip() if " " in low else ""
            if arg == "cycle":
                order = ["collapsed", "hidden", "expanded"]
                trace_mode = order[(order.index(trace_mode) + 1) % len(order)]
                labels = {
                    "collapsed": t("cli.trace.mode_collapsed_ctrlo"),
                    "hidden": t("cli.trace.mode_hidden_ctrlo"),
                    "expanded": t("cli.trace.mode_expanded_ctrlo"),
                }
                console.print(labels[trace_mode])
            elif arg == "on":
                trace_mode = "expanded"
                console.print(t("cli.trace.switched_on"))
            elif arg in {"off", "collapse", "collapsed"}:
                trace_mode = "collapsed"
                console.print(t("cli.trace.switched_off"))
            elif arg in {"hide", "none", "mute"}:
                trace_mode = "hidden"
                console.print(t("cli.trace.switched_hide"))
            else:
                print_full_trace(console, last_trace["steps"], last_trace["elapsed_s"])
            continue
        if low in {"/browser", "/webwindow"} or low.startswith("/browser "):
            arg = low.split(" ", 1)[1].strip() if " " in low else "toggle"
            if arg not in {"show", "hide", "toggle", "start", "open", "relaunch", "restart"}:
                arg = "toggle"
            toggle_browser_window(console, client, base_url, arg)
            state_cache["ts"] = 0.0
            continue
        if low in {"/help", "help", "?"}:
            print_help(console)
            continue
        if low == "/clear":
            console.clear()
            state_cache["data"] = fetch_state(client, base_url)
            state_cache["ts"] = time.monotonic()
            print_banner(console, base_url, state_cache["data"])
            continue

        handled, expanded_prompt = feature_router.handle_command(
            user_in=user_in,
            console=console,
            client=client,
            base_url=base_url,
            send_turn=_send_turn,
            fetch_state=lambda: fetch_state(client, base_url),
        )
        if handled:
            if expanded_prompt:
                _send_turn(expanded_prompt)
            continue

        _send_turn(user_in)


def _resolve_non_interactive_prompt(prompt_arg: Optional[str], stdin_is_tty: bool, stdin_text: str) -> Optional[str]:
    """Combine -p argument and piped stdin cleanly for script/harness invocation."""
    piped = stdin_text.strip() if not stdin_is_tty else ""
    if prompt_arg is None:
        return piped if piped else None
    if prompt_arg == "-":
        return piped
    if piped:
        return f"{prompt_arg}\n\n---\n[Piped Stdin]\n{piped}"
    return prompt_arg


def send_callback(
    client: httpx.Client,
    base_url: str,
    token: str,
    target: str,
    prompt: str,
    *,
    caller: str = "",
    caller_prefix: str = "CLI",
    wait_lock: float = 30.0,
    restore_chat: bool = False,
    apply_prefix: bool = False,
    json_output: bool = False,
) -> int:
    payload = {
        "target": target,
        "message": prompt,
        "caller": caller,
        "caller_prefix": caller_prefix,
        "wait_lock_sec": wait_lock,
        "restore_url": restore_chat,
        "apply_prefix": apply_prefix,
    }
    try:
        r = client.post(
            f"{base_url}/api/callback",
            headers={"x-goog-api-key": token},
            json=payload,
            timeout=max(120.0, wait_lock + 620.0),
        )
    except Exception as exc:
        if json_output:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        else:
            print(f"Callback request failed: {exc}", file=sys.stderr)
        return 1
    ct = r.headers.get("content-type", "")
    data: dict = {"ok": False, "error": r.text}
    if ct.startswith("application/json"):
        try:
            parsed = r.json()
            if isinstance(parsed, dict):
                data = parsed
        except Exception:
            pass
    if json_output:
        print(json.dumps(data, ensure_ascii=False))
    elif r.status_code == 200 and data.get("ok"):
        print(data.get("reply") or "")
    else:
        print(f"Callback failed (HTTP {r.status_code}): {data.get('error') or data}", file=sys.stderr)
    return 4 if r.status_code == 409 else (0 if (r.status_code == 200 and data.get("ok")) else 1)


def main() -> int:
    parser = argparse.ArgumentParser(description="Standalone Open-Source TUI CLI for Gemini Web Local Bridge")
    parser.add_argument(
        "-p",
        "--print",
        dest="prompt",
        nargs="?",
        const="-",
        default=None,
        help="Run a single prompt non-interactively (supports piped stdin, e.g. echo hi | cli.py -p)",
    )
    parser.add_argument(
        "--json",
        dest="json_output",
        action="store_true",
        help="Emit structured JSON output in non-interactive -p mode",
    )
    parser.add_argument("--target", "--chat", dest="target", default="", help="Target conversation URL, ID, or title for directed callback")
    parser.add_argument("--caller", default="", help="Caller tag prepended to callback messages")
    parser.add_argument("--caller-prefix", dest="caller_prefix", default="CLI", help="Optional prefix before caller tag (default: CLI; pass empty string for [<caller>])")
    parser.add_argument("--wait-lock", dest="wait_lock", type=float, default=30.0, help="Seconds to wait for anti-collision lock (0 = fail fast with exit 4)")
    parser.add_argument("--restore-chat", dest="restore_chat", action="store_true", help="Restore previous conversation URL after callback finishes")
    parser.add_argument("--with-mcp-prefix", dest="with_mcp_prefix", action="store_true", help="Keep @MCP prefix during callback")
    parser.add_argument("--classic", dest="classic_tui", action="store_true", help="Use classic readline PromptSession TUI instead of full-screen docked TUI")
    args = parser.parse_args()

    base_url, token = load_connection()
    if not token:
        print(f"Missing bridge_token in {SECRETS_PATH}. Start the bridge first.", file=sys.stderr)
        return 1

    stdin_is_tty = sys.stdin.isatty()
    stdin_text = "" if stdin_is_tty else sys.stdin.read()
    non_interactive_prompt = _resolve_non_interactive_prompt(args.prompt, stdin_is_tty, stdin_text)

    with httpx.Client(trust_env=False) as client:
        if non_interactive_prompt is not None:
            if args.target:
                return send_callback(
                    client, base_url, token, args.target, non_interactive_prompt,
                    caller=args.caller, caller_prefix=args.caller_prefix, wait_lock=args.wait_lock,
                    restore_chat=args.restore_chat, apply_prefix=args.with_mcp_prefix,
                    json_output=args.json_output,
                )
            return stream_plain(client, base_url, token, non_interactive_prompt, json_output=args.json_output)
        if not args.classic_tui:
            try:
                from bridge.tui_app import run_fullscreen_tui
                rc, wants_classic = run_fullscreen_tui(sys.modules[__name__], client, base_url, token)
                if not wants_classic:
                    return rc
            except Exception as exc:
                print(f"[TUI] Falling back to classic mode: {exc}", file=sys.stderr)
        return run_tui(client, base_url, token)


if __name__ == "__main__":
    raise SystemExit(main())
