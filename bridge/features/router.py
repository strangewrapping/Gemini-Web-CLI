"""Unified CLI command router & prompt preprocessor for v1.1 modular features.

Keeps bridge/cli.py thin and clean: cli.py delegates v1.1 slash commands,
prompt mention expansion (@file:/@git), project memory injection (GEMINI.md),
and custom commands (.gemini-bridge/commands/*.md) to FeatureRouter.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx
from rich.console import Console
from rich.table import Table

from bridge.i18n import get_language, t

from .checkpoint import (
    build_review_prompt,
    create_checkpoint,
    list_checkpoints,
    restore_checkpoint,
)
from .context_inject import expand_prompt_mentions
from .custom_commands import CustomCommand, discover_custom_commands
from .lsm_workspace import (
    copy_to_clipboard,
    handle_cd_command,
    handle_lsm_command,
    is_safe_lsm_workspace,
    print_workspace,
)
from .memory import (
    find_project_memory,
    init_project_memory,
    load_project_memory,
    wrap_prompt_with_memory,
)
from .plan_mode import PlanState
from .router_workflows import handle_goal_command, handle_plan_command
from .updater import APP_VERSION, check_for_updates, run_safe_update

SendTurnCallback = Callable[[str], Tuple[int, str]]
FetchStateCallback = Callable[[], Optional[Dict[str, Any]]]


class FeatureRouter:
    """Stateful facade bridging v1.1 modular features into the interactive TUI."""

    def __init__(
        self,
        project_root: Path,
        cwd: Optional[Path] = None,
        reserved_commands: Tuple[str, ...] = (),
    ) -> None:
        self.project_root = project_root.resolve()
        self.cwd = (cwd or Path.cwd()).resolve()
        self.goals_dir = self.project_root / "goals"
        self.reserved_commands = reserved_commands

        self.plan_state = PlanState()
        self.memory_enabled: bool = True
        self._memory_injected_for_session: bool = False
        self.custom_commands: Dict[str, CustomCommand] = {}
        self.reload_custom_commands()

    def reload_custom_commands(self) -> Dict[str, CustomCommand]:
        self.custom_commands = discover_custom_commands(
            self.cwd,
            self.project_root,
            reserved=self.reserved_commands,
        )
        return self.custom_commands

    def extra_slash_entries(self) -> List[Tuple[str, str]]:
        """Return dynamically discovered custom commands for the / autocomplete menu."""
        return [
            (cmd.slash, t("feat.router.custom_prefix", desc=cmd.description))
            for cmd in self.custom_commands.values()
        ]

    def reset_session_memory_flag(self) -> None:
        self._memory_injected_for_session = False

    def preprocess_prompt(self, user_in: str, console: Console) -> str:
        """Expand @file:/@git mentions and inject GEMINI.md on the first session turn."""
        low = user_in.strip().lower()
        # Keep built-in server slash commands untouched (e.g. /new, /clear, /compact, /handoff, /usage, /resume)
        if low.startswith("/") and not low.startswith(("/web ", "/raw ", "/mcp ")):
            if low in {"/new", "/clear", "/handoff", "/compact"}:
                self.reset_session_memory_flag()
            return user_in

        res = expand_prompt_mentions(user_in, self.cwd)
        for w in res.warnings:
            console.print(f"[#eab308]{w}[/]")
        if res.injected_files or res.injected_dirs or res.injected_git:
            tags = [f"@file:{f}" for f in res.injected_files]
            if res.injected_dirs:
                kb = max(1, res.packed_bytes // 1024)
                tags.extend(res.injected_dirs)
                extra = f" ({res.packed_file_count} files, ~{kb} KB"
                if res.skipped_sensitive_count:
                    extra += f", skipped {res.skipped_sensitive_count} sensitive"
                extra += ")"
                tags[-1] = tags[-1] + extra
            if res.injected_git:
                tags.append("@git")
            console.print(t("feat.router.ctx_attached", tags=", ".join(tags)))

        prompt = res.prompt
        if self.memory_enabled and not self._memory_injected_for_session and not low.startswith("/raw "):
            mem = load_project_memory(self.cwd)
            if mem is not None:
                prompt = wrap_prompt_with_memory(prompt, mem)
                self._memory_injected_for_session = True
                console.print(t("feat.router.mem_loaded", name=mem.path.name))
        return prompt

    def _trigger_handoff(self, client: httpx.Client, base_url: str) -> Tuple[bool, str]:
        try:
            r = client.post(f"{base_url}/api/session/handoff", timeout=180.0)
            data = r.json() if r.status_code == 200 else {}
            if data.get("ok"):
                self.reset_session_memory_flag()
                return True, str(data.get("handoff_path") or "handoff ok")
            return False, str(data.get("error") or f"HTTP {r.status_code}")
        except Exception as exc:
            return False, str(exc)

    def handle_command(
        self,
        user_in: str,
        console: Console,
        client: httpx.Client,
        base_url: str,
        send_turn: SendTurnCallback,
        fetch_state: FetchStateCallback,
    ) -> Tuple[bool, Optional[str]]:
        """Handle v1.1 slash commands.

        Returns `(handled, prompt_to_send)`:
          - `(True, None)`: command completely handled locally (no further turn needed).
          - `(True, prompt)`: command expanded into a prompt that cli.py should send normally.
          - `(False, None)`: not a v1.1 command; cli.py proceeds with its normal flow.
        """
        raw = user_in.strip()
        if not raw.startswith("/"):
            return False, None

        parts = raw.split(" ", 1)
        cmd = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        if cmd == "/pwd":
            self._print_workspace(console)
            return True, None

        if cmd in {"/cd", "/add-dir"}:
            self._handle_cd(arg, console)
            return True, None

        if cmd == "/lsm":
            self._handle_lsm(arg, console, client=client, base_url=base_url)
            return True, None

        if cmd == "/mcp":
            sub_tok = (arg.split(" ", 1)[0].lower() if arg else "")
            if not arg or sub_tok in {"status", "mode", "url", "token", "pin", "start", "restart", "stop"}:
                self._handle_lsm(arg or "status", console, client=client, base_url=base_url)
                return True, None
            return False, None

        if cmd == "/init":
            force = "--force" in arg.split()
            ok, path, msg = init_project_memory(self.cwd, force=force)
            style = "#22c55e" if ok else "#eab308"
            console.print(f"[{style}]{msg}[/]")
            if ok:
                self.reset_session_memory_flag()
            return True, None

        if cmd == "/memory":
            sub = arg.lower()
            if sub == "on":
                self.memory_enabled = True
                self.reset_session_memory_flag()
                console.print(t("feat.router.mem_on"))
            elif sub == "off":
                self.memory_enabled = False
                console.print(t("feat.router.mem_off"))
            else:
                mem_path = find_project_memory(self.cwd)
                status = t("feat.router.mem_status_on") if self.memory_enabled else t("feat.router.mem_status_off")
                found_str = str(mem_path) if mem_path else t("feat.router.mem_not_found")
                console.print(t("feat.router.mem_info", status=status, found=found_str))
            return True, None

        if cmd == "/commands":
            self.reload_custom_commands()
            if not self.custom_commands:
                console.print(t("feat.router.no_custom_cmds"))
                return True, None
            tbl = Table(title=t("feat.router.custom_cmds_title"), border_style="#334155", header_style="bold #93c5fd")
            tbl.add_column(t("feat.router.col_command"), style="bold #60a5fa", no_wrap=True)
            tbl.add_column(t("feat.router.col_description"), style="#e2e8f0")
            tbl.add_column(t("feat.router.col_source"), style="#64748b")
            for c in self.custom_commands.values():
                tbl.add_row(c.slash, c.description, str(c.source_path))
            console.print(tbl)
            return True, None

        if cmd in {"/checkpoint", "/rewind"}:
            self._handle_checkpoint(arg, console)
            return True, None

        if cmd == "/review":
            ok, prompt_or_err = build_review_prompt(self.cwd, focus=arg)
            if not ok:
                console.print(f"[#eab308]{prompt_or_err}[/]")
                return True, None
            console.print(t("feat.router.review_sending"))
            return True, prompt_or_err

        if cmd == "/plan":
            return self._handle_plan(arg, console, client, base_url, send_turn, fetch_state)

        if cmd == "/goal":
            self._handle_goal(arg, console, client, base_url, send_turn, fetch_state)
            return True, None

        if cmd == "/reload":
            self._handle_reload_extension(console, client, base_url)
            return True, None

        if cmd == "/update":
            self._handle_update(arg, console, client, base_url, fetch_state)
            return True, None

        # Check user-defined custom slash commands
        self.reload_custom_commands()
        if cmd in self.custom_commands:
            cc = self.custom_commands[cmd]
            rendered = cc.render(arg)
            console.print(t("feat.router.exec_custom", slash=cc.slash, filename=cc.source_path.name))
            return True, rendered

        return False, None

    def _print_workspace(self, console: Console) -> None:
        print_workspace(self.cwd, console)

    def _copy_to_clipboard(self, text: str) -> bool:
        return copy_to_clipboard(text)

    def _handle_lsm(self, arg: str, console: Console, *, client: Any = None, base_url: str = "") -> None:
        handle_lsm_command(self.cwd, arg, console, client=client, base_url=base_url)

    @staticmethod
    def _is_safe_lsm_workspace(target: Path) -> bool:
        return is_safe_lsm_workspace(target)

    def _handle_cd(self, arg: str, console: Console) -> None:
        handle_cd_command(self, arg, console)

    def _handle_checkpoint(self, arg: str, console: Console) -> None:
        sub_parts = arg.split(" ", 1) if arg else ["list"]
        sub = sub_parts[0].lower()
        rest = sub_parts[1].strip() if len(sub_parts) > 1 else ""

        if sub == "save":
            ok, msg, _ = create_checkpoint(self.cwd, note=rest)
            console.print(f"[{'#22c55e' if ok else '#ef4444'}]{msg}[/]")
            return
        if sub == "restore":
            if not rest:
                console.print(t("feat.router.cp_restore_usage"))
                return
            ok, msg = restore_checkpoint(self.cwd, rest)
            console.print(f"[{'#22c55e' if ok else '#ef4444'}]{msg}[/]")
            return
        # default: list
        ok, items, err = list_checkpoints(self.cwd)
        if not ok:
            console.print(f"[#eab308]{err}[/]")
            return
        if not items:
            console.print(t("feat.router.cp_empty"))
            return
        tbl = Table(title=t("feat.router.cp_title"), border_style="#334155", header_style="bold #93c5fd")
        tbl.add_column("ID", style="bold #60a5fa", no_wrap=True)
        tbl.add_column("Commit", style="#c084fc", no_wrap=True)
        tbl.add_column("Created", style="#94a3b8", no_wrap=True)
        tbl.add_column("Note", style="#e2e8f0")
        for cp in items[:15]:
            tbl.add_row(cp.checkpoint_id, cp.commit_hash[:8], cp.created_at, cp.note)
        console.print(tbl)

    def _handle_reload_extension(
        self,
        console: Console,
        client: Optional[httpx.Client],
        base_url: str,
    ) -> bool:
        if client is None or not base_url:
            console.print(t("feat.router.reload_not_ready"))
            return False
        console.print(t("feat.router.reload_sending"))
        try:
            r = client.post(f"{base_url}/api/extension/reload", timeout=18.0)
            if r.status_code == 503:
                console.print(t("feat.router.reload_no_ext"))
                return False
            data = r.json() if r.status_code == 200 else {}
            if data.get("ok") and data.get("reconnected"):
                old_v = data.get("old_version") or "?"
                new_v = data.get("new_version") or "?"
                console.print(t("feat.router.reload_ok", old_v=old_v, new_v=new_v))
                return True
            if data.get("ok"):
                console.print(f"[#eab308]{data.get('error') or t('feat.router.reload_sent')}[/]")
                return True
            console.print(f"[#eab308]{data.get('error') or t('feat.router.reload_http_err', code=r.status_code)}[/]")
            return False
        except Exception as exc:
            console.print(t("feat.router.reload_exc", exc=exc))
            return False

    def _handle_update(
        self,
        arg: str,
        console: Console,
        client: Optional[httpx.Client],
        base_url: str,
        fetch_state: FetchStateCallback,
    ) -> None:
        tokens = set(arg.lower().split()) if arg else set()
        st = fetch_state() or {}
        cfg = st.get("config") if isinstance(st.get("config"), dict) else None
        lang = get_language(cfg)

        if "--check" in tokens or "check" in tokens:
            console.print(t("feat.router.upd_checking", lang=lang, version=APP_VERSION))
            res = check_for_updates(self.project_root, current_version=APP_VERSION, config=cfg, force=True)
            if res.disabled:
                console.print(t("feat.router.upd_disabled", lang=lang))
                return
            if res.error:
                console.print(t("feat.router.upd_err", lang=lang, err=res.error))
                return
            if res.has_update and res.latest_version:
                console.print(
                    t(
                        "feat.router.upd_available",
                        lang=lang,
                        latest=res.latest_version,
                        current=APP_VERSION,
                        url=res.release_url,
                    )
                )
            else:
                ver_label = f"v{res.latest_version}" if res.latest_version else f"v{APP_VERSION}"
                console.print(t("feat.router.upd_latest", lang=lang, current=APP_VERSION, remote=ver_label))
            return

        console.print(t("feat.router.upd_pulling", lang=lang))
        out = run_safe_update(self.project_root)
        if not out.ok:
            console.print(f"[#eab308]{out.message}[/]")
            return
        style = "#22c55e" if out.updated else "#94a3b8"
        console.print(f"[{style}]{out.message}[/]")
        if out.updated and out.extension_changed and client is not None and base_url:
            self._handle_reload_extension(console, client, base_url)

    def _handle_plan(
        self,
        arg: str,
        console: Console,
        client: httpx.Client,
        base_url: str,
        send_turn: SendTurnCallback,
        fetch_state: FetchStateCallback,
    ) -> Tuple[bool, Optional[str]]:
        return handle_plan_command(self, arg, console, client, base_url, send_turn, fetch_state)

    def _handle_goal(
        self,
        arg: str,
        console: Console,
        client: httpx.Client,
        base_url: str,
        send_turn: SendTurnCallback,
        fetch_state: FetchStateCallback,
    ) -> None:
        handle_goal_command(self, arg, console, client, base_url, send_turn, fetch_state)
