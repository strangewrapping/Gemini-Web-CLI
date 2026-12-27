"""English locale strings for features, router, goal runner, and server messages."""

from __future__ import annotations

from typing import Dict

EN_FEATURE_MESSAGES: Dict[str, str] = {
    # Features: Custom commands
    "feat.custom_cmd.default_desc": "Custom command ({name})",
    # Features: Context inject
    "feat.ctx.file_not_found": "@file not found: {path}",
    "feat.ctx.file_read_failed": "@file read failed ({path}): {exc}",
    "feat.ctx.file_binary_skipped": "@file skipped binary file: {path}",
    "feat.ctx.git_skipped": "@git skipped: {reason}",
    # Features: Memory
    "feat.memory.exists": "{name} already exists. Use `/init --force` to overwrite.",
    "feat.memory.generated": "Generated project memory file: {path}",
    # Features: Checkpoint & Review
    "feat.cp.not_git_create": "Current directory is not a Git repository; cannot create /checkpoint snapshot.",
    "feat.cp.no_initial_commit": "Git repository has no initial commit yet; cannot create snapshot: {err}",
    "feat.cp.ref_failed": "Failed to save snapshot ref: {err}",
    "feat.cp.created": "Created snapshot `{id}` ({sha})",
    "feat.cp.not_git_list": "Current directory is not a Git repository.",
    "feat.cp.not_git_restore": "Current directory is not a Git repository; cannot restore.",
    "feat.cp.not_found": "Snapshot `{id}` not found. Run `/checkpoint list` first.",
    "feat.cp.reset_failed": "Failed to reset working tree: {err}",
    "feat.cp.apply_failed": "Failed to apply snapshot diff: {err}",
    "feat.cp.restored": "Restored snapshot `{id}` ({sha})",
    "feat.review.no_changes": "No uncommitted tracked changes in working tree; nothing to /review.",
    "feat.review.focus_line": "\nFocus area: {focus}\n",
    "feat.review.prompt_body": (
        "Please perform a thorough code review of the following uncommitted Git working-tree changes "
        "(analyze and advise only — do NOT modify files directly):\n"
        "1. **Critical Bugs / Regressions** (cite exact file names and issues)\n"
        "2. **Edge Cases, Error Handling & Security Risks**\n"
        "3. **Maintainability & Test Coverage Suggestions**\n"
        "4. **Final Verdict**: Ready to commit / Needs changes before commit\n"
        "{focus_line}\n---\n{git_ctx}"
    ),
    # Features: Goal Runner
    "feat.goal.checkpoint_ok": "[#22c55e]Safety snapshot:[/] {msg}",
    "feat.goal.checkpoint_skip": "[#64748b]Skipped safety snapshot: {msg}[/]",
    "feat.goal.quota_pause_reason": "Official web quota remaining ({rem_pct}%) <= guard threshold ({min_pct}%); auto-paused.",
    "feat.goal.quota_pause_log": "[bold #eab308]{reason}[/] Resume later with `/goal resume {goal_id}`.",
    "feat.goal.auto_handoff_start": "[#eab308]Context usage at {ctx_pct}%, triggering /handoff to roll into a fresh session...[/]",
    "feat.goal.auto_handoff_ok": "[#22c55e]Auto Handoff complete (#{count}):[/] {msg}",
    "feat.goal.auto_handoff_fail": "[#eab308]Auto Handoff did not succeed ({msg}); continuing current session.[/]",
    "feat.goal.steering_injected": "[#60a5fa]Detected STEERING.md update; injected into this turn.[/]",
    "feat.goal.ctrl_c_reason": "User paused goal via Ctrl+C.",
    "feat.goal.ctrl_c_log": "[#eab308]Paused and saved progress. Resume anytime with `/goal resume {goal_id}`.[/]",
    "feat.goal.consecutive_err_reason": "Failed {count} times in a row; circuit breaker triggered.",
    "feat.goal.blocked_default": "Model requested human intervention",
    "feat.goal.blocked_reason": "Model reported blocker: {reason}",
    "feat.goal.blocked_log": "[bold #eab308]Goal paused (needs human input):[/] {reason}",
    "feat.goal.verifying": "[#60a5fa]Model declared completion; running local verify command:[/] `{cmd}`",
    "feat.goal.verify_ok_reason": "Goal completed and passed local verification.",
    "feat.goal.verify_ok_log": "[bold #22c55e]✓ Goal {goal_id} completed and verified![/]",
    "feat.goal.verify_fail_log": "[bold #eab308]✗ Verification failed (exit {rc}); rejected completion and feeding back to next turn.[/]",
    "feat.goal.done_reason": "Goal completed.",
    "feat.goal.done_log": "[bold #22c55e]✓ Goal {goal_id} completed![/]",
    "feat.goal.cooldown_ctrl_c_reason": "User pressed Ctrl+C during turn cooldown.",
    "feat.goal.max_turns_reason": "Reached max turns limit ({max_turns} turns); auto-paused.",
    "feat.goal.max_turns_log": "[bold #eab308]{reason}[/] Increase `--max` or run `/goal resume {goal_id}` to continue.",
    # Features: Router
    "feat.router.custom_prefix": "[Custom] {desc}",
    "feat.router.ctx_attached": "[#64748b]Attached local context: {tags}[/]",
    "feat.router.mem_loaded": "[#64748b]Loaded project memory: {name}[/]",
    "feat.router.mem_on": "[#22c55e]Project memory auto-injection enabled (effective on next new conversation).[/]",
    "feat.router.mem_off": "[#94a3b8]Project memory auto-injection disabled.[/]",
    "feat.router.mem_status_on": "Enabled",
    "feat.router.mem_status_off": "Disabled",
    "feat.router.mem_not_found": "No GEMINI.md / AGENTS.md detected (use /init to generate)",
    "feat.router.mem_info": "[#60a5fa]Project memory injection:[/] {status}  ·  File: {found}",
    "feat.router.no_custom_cmds": (
        "[#94a3b8]No custom commands yet. Create `.gemini-bridge/commands/<name>.md` (supports `$ARGUMENTS` placeholder), "
        "and type `/` to see it in the autocomplete menu.[/]"
    ),
    "feat.router.custom_cmds_title": "Loaded Custom Slash Commands",
    "feat.router.col_command": "Command",
    "feat.router.col_description": "Description",
    "feat.router.col_source": "Source",
    "feat.router.review_sending": "[#60a5fa]Sending uncommitted Git diff to Gemini for code review...[/]",
    "feat.router.exec_custom": "[#64748b]Running custom command {slash} ({filename})[/]",
    "feat.router.cp_restore_usage": "[#eab308]Usage: /checkpoint restore <snapshot_id> (check `/checkpoint list` first)[/]",
    "feat.router.cp_empty": "[#94a3b8]No snapshots yet. Use `/checkpoint save [note]` to create a safety snapshot.[/]",
    "feat.router.cp_title": "Git Safety Snapshots (/checkpoint restore <ID> to rollback)",
    "feat.router.reload_not_ready": "[#eab308]Bridge client not ready; retry later or refresh manually in edge://extensions.[/]",
    "feat.router.reload_sending": "[#60a5fa]Sending hot-reload command to browser extension (chrome.runtime.reload)...[/]",
    "feat.router.reload_no_ext": "[#eab308]No connected browser extension detected. Ensure the dedicated browser is open and signed into Gemini.[/]",
    "feat.router.reload_ok": "[bold #22c55e]✓ Browser extension hot-reloaded & reconnected ({old_v} -> {new_v})[/]",
    "feat.router.reload_sent": "Reload command sent; waiting for extension to reconnect.",
    "feat.router.reload_http_err": "Extension hot-reload failed (HTTP {code})",
    "feat.router.reload_exc": "[#eab308]Extension hot-reload failed: {exc} (you can refresh manually in edge://extensions)[/]",
    "feat.router.plan_inactive": "[#94a3b8]Not currently in plan mode. Usage: `/plan <task>` (read-only planning, no file edits)[/]",
    "feat.router.plan_status_body": (
        "Objective: {objective}\n"
        "Plan generated: {generated}\n"
        "Actions: `/plan run` (execute) · `/plan goal [--verify \"cmd\"]` (autonomous loop) · `/plan off` (exit)"
    ),
    "feat.router.plan_yes": "Yes",
    "feat.router.plan_no": "No",
    "feat.router.plan_title": "[bold #60a5fa]/plan Mode[/]",
    "feat.router.plan_off": "[#94a3b8]Exited /plan mode.[/]",
    "feat.router.plan_no_plan": "[#eab308]No plan generated yet. Run `/plan <task>` first.[/]",
    "feat.router.plan_exec": "[#22c55e]Plan approved; executing step by step...[/]",
    "feat.router.plan_start": "[#60a5fa]Entering read-only /plan mode; generating implementation plan (no files will be modified)...[/]",
    "feat.router.plan_recorded": "[#22c55e]Plan recorded.[/] Type `/plan run` to execute now, `/plan goal --verify \"pytest\"` for an autonomous loop, or `/plan off` to cancel.",
    "feat.router.goal_help_body": (
        "Usage:\n"
        "  [bold #60a5fa]/goal <objective>[/] [--verify \"pytest\"] [--max 12] [--cooldown 3] [--min-quota 10] [--no-checkpoint]\n"
        "  [bold #60a5fa]/goal list[/]             List goal history\n"
        "  [bold #60a5fa]/goal status [id][/]      Show latest or specific goal status\n"
        "  [bold #60a5fa]/goal resume [id][/]      Resume a paused/interrupted goal\n"
        "\nMid-flight steering: create/edit `STEERING.md` in your project; injected on the next turn.\n"
        "Safety guards: 3s turn cooldown, 12-turn cap, auto-pause when web quota <=10%."
    ),
    "feat.router.goal_help_title": "[bold #c084fc]/goal Autonomous Loop[/]",
    "feat.router.goal_list_empty": "[#94a3b8]No goal records yet.[/]",
    "feat.router.goal_list_title": "Goal History (goals/)",
    "feat.router.goal_not_found": "[#94a3b8]No matching goal record found.[/]",
    "feat.router.goal_none": "(none)",
    "feat.router.goal_status_body": (
        "ID: {goal_id}\n"
        "Status: {status}  ·  Turns: {turns}/{max_turns}  ·  Handoffs: {handoffs}\n"
        "Verify cmd: {verify_cmd}  ·  Snapshot: {checkpoint_id}\n"
        "Objective: {objective}\n"
        "Stop reason: {stop_reason}"
    ),
    "feat.router.goal_status_title": "[bold #c084fc]Goal Status: {goal_id}[/]",
    "feat.router.goal_no_resumable": "[#eab308]No resumable goal found (check `/goal list`).[/]",
    "feat.router.goal_extended_turns": "[#60a5fa]Max turns reached; auto-extended limit to {max_turns} turns for this resume.[/]",
    "feat.router.goal_resuming": "[#22c55e]Resuming goal {goal_id} (turn {turn})...[/]",
    "feat.router.goal_need_objective": "[#eab308]Please provide a clear objective, e.g.: `/goal Fix login unit tests --verify \"pytest\"`[/]",
    # Server
    "srv.history.empty": "No history conversations found in the left sidebar (ensure you are signed into `https://gemini.google.com/app` with at least one chat).",
    "srv.history.list_header": "**Recent Gemini Web Conversations:**\n",
    "srv.history.current_mark": " *(current)*",
    "srv.history.list_footer": "\nType `/history <number>` (e.g. `/history 2`) or `/resume <keyword>` to switch and continue.",
    "srv.history.list_err": "Failed to fetch conversation list: `{exc}`",
    "srv.history.switched": "Switched to conversation: **{title}**\n\nSend a message to continue in this conversation.",
    "srv.history.not_found": "matching conversation not found",
    "srv.history.switch_err": "Failed to switch conversation: {err}",
    "srv.ext.reload_timeout": "Extension reload request failed or timed out: {exc} (you can refresh manually in edge://extensions)",
    "srv.ext.reload_wait": "Extension reload triggered, but reconnection was not detected within 10s; wait a few seconds or check the extensions page.",
    "srv.browser.no_proc": "No matching Gemini browser process found for the active profile.",
    "srv.browser.mac_accessibility": "macOS Accessibility permission required: enable your terminal (Terminal / iTerm2) or Python in System Settings -> Privacy & Security -> Accessibility, then retry.",
    "srv.browser.mac_automation": "macOS Automation permission required: allow your terminal (Terminal / iTerm2) or Python to control System Events in System Settings -> Privacy & Security -> Automation, then retry.",
    "srv.browser.mac_no_gui": "No controllable GUI browser process found in System Events.",
    "srv.browser.mac_no_window": "Dedicated browser process is running, but no controllable visible window was found (it may still be starting or all windows were closed).",
}
