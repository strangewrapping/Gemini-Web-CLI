"""Handlers for /plan and /goal interactive workflows delegated by FeatureRouter."""

from __future__ import annotations

import time
from typing import Any, Callable, Dict, Optional, Tuple

import httpx
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from bridge.i18n import t

from .goal_runner import (
    GoalState,
    latest_resumable_goal,
    list_goals,
    load_goal,
    parse_goal_args,
    run_goal_loop,
)
from .plan_mode import build_plan_execution_prompt, build_plan_prompt

SendTurnCallback = Callable[[str], Tuple[int, str]]
FetchStateCallback = Callable[[], Optional[Dict[str, Any]]]


def handle_plan_command(
    router: Any,
    arg: str,
    console: Console,
    client: httpx.Client,
    base_url: str,
    send_turn: SendTurnCallback,
    fetch_state: FetchStateCallback,
) -> Tuple[bool, Optional[str]]:
    low = arg.lower()
    if not arg or low == "status":
        if not router.plan_state.active:
            console.print(t("feat.router.plan_inactive"))
        else:
            gen = t("feat.router.plan_yes") if router.plan_state.last_plan else t("feat.router.plan_no")
            console.print(
                Panel(
                    t("feat.router.plan_status_body", objective=router.plan_state.objective, generated=gen),
                    title=t("feat.router.plan_title"),
                    border_style="#334155",
                )
            )
        return True, None

    if low == "off":
        router.plan_state.clear()
        console.print(t("feat.router.plan_off"))
        return True, None

    if low == "run":
        if not router.plan_state.last_plan:
            console.print(t("feat.router.plan_no_plan"))
            return True, None
        exec_prompt = build_plan_execution_prompt(router.plan_state)
        router.plan_state.clear()
        console.print(t("feat.router.plan_exec"))
        return True, exec_prompt

    if low == "goal" or low.startswith("goal "):
        if not router.plan_state.last_plan:
            console.print(t("feat.router.plan_no_plan"))
            return True, None
        extra_flags = arg[4:].strip()
        combined_obj = f"{router.plan_state.objective}\n\nApproved Plan:\n{router.plan_state.last_plan}"
        _, cfg = parse_goal_args(extra_flags)
        router.plan_state.clear()
        state = GoalState(
            goal_id=f"goal_{time.strftime('%Y%m%d_%H%M%S')}",
            objective=combined_obj,
            cwd=str(router.cwd),
            config=cfg,
        )
        run_goal_loop(
            state=state,
            goals_dir=router.goals_dir,
            send_turn=send_turn,
            fetch_state=fetch_state,
            trigger_handoff=lambda: router._trigger_handoff(client, base_url),
            log=lambda m: console.print(m),
        )
        return True, None

    router.plan_state.start(arg)
    plan_prompt = build_plan_prompt(arg)
    console.print(t("feat.router.plan_start"))
    rc, answer = send_turn(plan_prompt)
    if rc == 0 and answer.strip():
        router.plan_state.record_plan(answer)
        console.print(t("feat.router.plan_recorded"))
    return True, None


def handle_goal_command(
    router: Any,
    arg: str,
    console: Console,
    client: httpx.Client,
    base_url: str,
    send_turn: SendTurnCallback,
    fetch_state: FetchStateCallback,
) -> None:
    if not arg or arg.lower() == "help":
        console.print(
            Panel(
                t("feat.router.goal_help_body"),
                title=t("feat.router.goal_help_title"),
                border_style="#334155",
            )
        )
        return

    parts = arg.split(" ", 1)
    sub = parts[0].lower()
    rest = parts[1].strip() if len(parts) > 1 else ""

    if sub == "list":
        goals = list_goals(router.goals_dir)
        if not goals:
            console.print(t("feat.router.goal_list_empty"))
            return
        tbl = Table(title=t("feat.router.goal_list_title"), border_style="#334155", header_style="bold #93c5fd")
        tbl.add_column("ID", style="bold #60a5fa", no_wrap=True)
        tbl.add_column("Status", style="#c084fc", no_wrap=True)
        tbl.add_column("Turns", style="#94a3b8", no_wrap=True)
        tbl.add_column("Objective", style="#e2e8f0")
        for g in goals[:15]:
            obj_short = g.objective.splitlines()[0][:55]
            tbl.add_row(g.goal_id, g.status, f"{g.current_turn}/{g.config.max_turns}", obj_short)
        console.print(tbl)
        return

    if sub == "status":
        g = load_goal(router.goals_dir, rest) if rest else (list_goals(router.goals_dir)[0] if list_goals(router.goals_dir) else None)
        if g is None:
            console.print(t("feat.router.goal_not_found"))
            return
        none_lbl = t("feat.router.goal_none")
        console.print(
            Panel(
                t(
                    "feat.router.goal_status_body",
                    goal_id=g.goal_id,
                    status=g.status,
                    turns=g.current_turn,
                    max_turns=g.config.max_turns,
                    handoffs=g.handoff_count,
                    verify_cmd=g.config.verify_cmd or none_lbl,
                    checkpoint_id=g.checkpoint_id or none_lbl,
                    objective=g.objective[:200],
                    stop_reason=g.stop_reason or none_lbl,
                ),
                title=t("feat.router.goal_status_title", goal_id=g.goal_id),
                border_style="#334155",
            )
        )
        return

    if sub == "resume":
        g = load_goal(router.goals_dir, rest) if rest else latest_resumable_goal(router.goals_dir)
        if g is None:
            console.print(t("feat.router.goal_no_resumable"))
            return
        if g.current_turn >= g.config.max_turns:
            g.config.max_turns += 6
            console.print(t("feat.router.goal_extended_turns", max_turns=g.config.max_turns))
        console.print(t("feat.router.goal_resuming", goal_id=g.goal_id, turn=g.current_turn))
        run_goal_loop(
            state=g,
            goals_dir=router.goals_dir,
            send_turn=send_turn,
            fetch_state=fetch_state,
            trigger_handoff=lambda: router._trigger_handoff(client, base_url),
            log=lambda m: console.print(m),
        )
        return

    objective, cfg = parse_goal_args(arg)
    if not objective:
        console.print(t("feat.router.goal_need_objective"))
        return
    state = GoalState(
        goal_id=f"goal_{time.strftime('%Y%m%d_%H%M%S')}",
        objective=objective,
        cwd=str(router.cwd),
        config=cfg,
    )
    run_goal_loop(
        state=state,
        goals_dir=router.goals_dir,
        send_turn=send_turn,
        fetch_state=fetch_state,
        trigger_handoff=lambda: router._trigger_handoff(client, base_url),
        log=lambda m: console.print(m),
    )
