"""Slash-command registry, subcommand hints, and interactive prompt_toolkit completer."""

from __future__ import annotations

import re
from typing import Dict, Iterable, Tuple

from prompt_toolkit.completion import Completer, Completion

from bridge.features import get_v11_slash_commands
from bridge.i18n import t


def get_slash_commands() -> list[Tuple[str, str]]:
    return [
        ("/clear", t("cmd.clear")),
        ("/compact", t("cmd.compact")),
        ("/context", t("cmd.context")),
        ("/resume", t("cmd.resume")),
        ("/model", t("cmd.model")),
        ("/think", t("cmd.think")),
        ("/permissions", t("cmd.permissions")),
        ("/mcp", t("cmd.mcp")),
        ("/vision", "自动看图中断续跑开关与上限 (/vision [status|on|off|interrupt|hops])"),
        ("/usage", t("cmd.usage")),
        ("/status", t("cmd.status")),
        *get_v11_slash_commands(),
        ("/theme", "切换暗黑 / 明亮界面模式 (/theme light|dark)"),
        ("/ui", t("cmd.ui")),
        ("/browser", t("cmd.browser")),
        ("/mode chat", t("cmd.mode_chat")),
        ("/mode task", t("cmd.mode_task")),
        ("/web", t("cmd.web")),
        ("/raw", t("cmd.raw")),
        ("/trace", t("cmd.trace")),
        ("/copy", t("cmd.copy")),
        ("/preview", "在终端预览最近生成的图片/文件，或 /preview <文件路径>"),
        ("/lang", t("cmd.lang")),
        ("/cls", "仅清空当前终端屏幕（不清空网页对话）"),
        ("/help", t("cmd.help")),
        ("/exit", t("cmd.exit")),
    ]


_THINK_SUBS: list[Tuple[str, str]] = [
    ("low", "低 · 快速、高效"),
    ("medium", "中 · 深度适中"),
    ("high", "高 · 超级详尽"),
    ("auto", "自动 · 根据需求调整"),
]
_PERM_SUBS: list[Tuple[str, str]] = [
    ("readonly", "[只读] 禁自动附带 MCP，禁自动放行"),
    ("ask", "[询问] 终端三选项交互确认（↑/↓+Enter）或网页确认"),
    ("auto", "[自动] 开启 Always Allow 全自动执行"),
]
_MCP_LSM_SUBS: list[Tuple[str, str]] = [
    ("on", "开启 MCP 总开关并立即实测连接"),
    ("off", "关闭 MCP 总开关（纯聊天，不自动挂载也不触发拦截）"),
    ("check", "立即实测三段链路（本机 LSM / 公网隧道 / Gemini 网页 @ 列表）"),
    ("status", "查看 MCP 总开关、三段健康状态与工作区"),
    ("mode smart", "自动按需：未热连/新会话/交接后自动挂一次，热连后免刷屏"),
    ("mode manual", "严格手动：不打 /mcp 绝不挂，显式打 /mcp 时保护不断连"),
    ("url", "复制 MCP Server 地址到剪贴板"),
    ("pin", "复制 OAuth Admin PIN（零明文回显）"),
    ("token", "复制当前会话 Bearer Token（零明文回显）"),
    ("start", "启动单机 local-shell-mcp 与隧道"),
    ("restart", "重启单机 local-shell-mcp 并对齐当前工作区"),
    ("stop", "停止单机 local-shell-mcp 并关闭隧道"),
]
_COMPACT_SUBS: list[Tuple[str, str]] = [
    ("status", "查看窗口基准、自动滚存阈值、留存比例与归档/删旧开关"),
    ("window 250k", "上下文基准 250K（省配额，默认）"),
    ("window 500k", "上下文基准 500K（Pro 均衡推荐）"),
    ("window 1m", "上下文基准 1M（极限长窗，注意 Pro 配额）"),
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
    "/vision": [
        ("status", "查看自动看图续跑状态、中断开关与允许目录"),
        ("on", "开启模型请求本地图片时自动贴图续跑"),
        ("off", "关闭自动看图续跑"),
        ("interrupt on", "检测到看图标记且未停时自动中断当前回合"),
        ("interrupt off", "仅在模型自然结束回合后贴图续跑（不主动按停止）"),
        ("hops 3", "设置单次任务最多连续自动看图轮数（1~8）"),
    ],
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
    "/clear": [("screen", "仅清屏（保留当前网页会话不重置）")],
    "/copy": [
        ("last", "复制最近一条 Gemini 完整回复（Markdown）"),
        ("code", "复制最近一段代码块"),
        ("prompt", "复制最近一次发送的提问"),
    ],
    "/queue": [
        ("list", "查看当前待发队列"),
        ("undo", "撤回最后一条排队消息并回填到输入框（快捷键 Alt+U / /undo）"),
        ("del 1", "撤回指定编号的排队消息（如 /queue del 1）"),
        ("clear", "清空全部待发排队消息"),
        ("pop", "同 undo，撤销最后一条排队消息"),
    ],
    "/lang": [("zh", "简体中文界面"), ("en", "English UI")],
    "/theme": [
        ("light", "明亮模式 · 暖米纸白 + 墨黑硬框 + 玫粉点缀"),
        ("dark", "暗黑模式 · 夜黑 + 蓝紫粉霓虹硬边"),
        ("toggle", "在暗黑与明亮模式之间切换"),
    ],
    "/tui": [("classic", "切回经典 readline 终端模式")],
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
    "/compact": "/compact [status|window 500k|threshold 60|retain 15|auto|archive|delete|resume]  ·  压缩滚存上下文",
    "/handoff": "/handoff  ·  同 /compact，压缩滚存并交接到新会话",
    "/context": "/context  ·  查看当前上下文占用比例、滚存阈值与记忆留存策略",
    "/resume": "/resume [编号|关键词]  ·  列出或切回历史会话（如 /resume 1，同 /history）",
    "/think": "/think <low|medium|high|auto>  ·  切换思考深度（同 /effort）",
    "/effort": "/effort <low|medium|high|auto>  ·  切换思考深度（同 /think）",
    "/model": "/model <模型名>  ·  模糊切换网页端模型，如 /model Neon 或 /model Carbon",
    "/mode": "/mode <chat|task>  ·  chat 开放全部模型与思考等级；task 为网页自主任务模式",
    "/permissions": "/permissions <readonly|ask|auto>  ·  切换权限模式（同 /perm / Shift+Tab）",
    "/perm": "/perm <readonly|ask|auto>  ·  切换权限模式（同 /permissions / Shift+Tab）",
    "/theme": "/theme [light|dark|toggle]  ·  切换暗黑/明亮界面（与伴生控制窗双向同步）",
    "/mcp": "/mcp [on|off|check|status|mode|url|pin|restart|stop] 管理单机 LSM，或 /mcp <指令> 本轮调用工具",
    "/vision": "/vision [status|on|off|interrupt on|off|hops <1-8>]  ·  模型请求本地图片时自动中断并贴图续跑",
    "/lsm": "/lsm [status|url|pin|token|start|restart|stop]  ·  同 /mcp 隧道管理",
    "/browser": "/browser [show|hide|start]  ·  显隐或误关后重启后台 Gemini 窗口",
    "/cd": "/cd <目录路径>  ·  切换只读分析工作区（同 /add-dir，支持拖入文件夹）",
    "/add-dir": "/add-dir <目录路径>  ·  同 /cd，切换工作区目录",
    "/copy": "/copy [last|code|prompt|<轮次>]  ·  复制完整回复或代码块（生成期间也可立即执行）",
    "/steer": "/steer <纠偏内容>  ·  生成期间一键打断当前回复并立即插话改向（也可用 Alt+S）",
    "/queue": "/queue [list|undo|del <编号>|clear]  ·  管理排队消息（快捷键 Alt+U 或 /undo 一键撤回并回填输入框）",
    "/undo": "/undo [编号]  ·  一键撤回排队中的待发消息并回填到输入框（快捷键 Alt+U）",
    "/review": "/review [关注重点]  ·  只读审查当前 Git 未提交 Diff",
    "/usage": "/usage  ·  同步官方额度并显示本地 5h / 今日账本（同 /cost）",
    "/cost": "/cost  ·  同 /usage，同步官方额度与本地用量账本",
    "/status": "/status  ·  查看桥接与连接诊断（同 /doctor）",
    "/doctor": "/doctor  ·  同 /status，查看桥接与连接诊断",
    "/reload": "/reload  ·  热重载 Chrome 扩展（改完扩展脚本后无需手动进扩展页）",
    "/plan": "/plan <任务描述> | status | run | goal | off  ·  先只读规划再执行",
    "/goal": '/goal <目标> [--verify "命令"] [--max 12] | list | resume',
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
        return out or [
            ("Auto", "自动 — 根据需求调整回答"),
            ("Helium", "日常帮助 — Helium"),
            ("Neon", "更深入的分析 — Neon"),
            ("Carbon", "代码和复杂工作 — Carbon"),
        ]

    def get_completions(self, document, complete_event) -> Iterable[Completion]:
        before = document.text_before_cursor
        m_at = re.search(r"(?:^|\s)(@[A-Za-z0-9_:]*)$", before)
        if m_at:
            token = m_at.group(1)
            tlow = token.lower()
            for item, desc in MENTION_COMPLETIONS:
                if item.lower().startswith(tlow) or tlow == "@":
                    yield Completion(item, start_position=-len(token), display=item, display_meta=desc)
            return

        stripped = before.lstrip()
        if not stripped.startswith("/"):
            return

        if " " in stripped:
            head, rest = stripped.split(" ", 1)
            head_low = head.lower()
            arg_low = rest.lstrip().lower()
            replace_len = len(rest.lstrip()) if rest.strip() else 0
            sub_entries = self._dynamic_models() if head_low == "/model" else SLASH_SUBCOMMANDS.get(head_low)
            if sub_entries:
                for sub_val, sub_desc in sub_entries:
                    if not arg_low or sub_val.lower().startswith(arg_low) or arg_low in sub_desc.lower():
                        yield Completion(sub_val, start_position=-replace_len, display=f"{head_low} {sub_val}", display_meta=sub_desc)
            return

        low = stripped.lower()
        entries = list(get_slash_commands())
        if callable(self._extra_provider):
            try:
                entries.extend(self._extra_provider())
            except Exception:
                pass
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
            yield Completion(cmd, start_position=-len(stripped), display=cmd, display_meta=desc)
