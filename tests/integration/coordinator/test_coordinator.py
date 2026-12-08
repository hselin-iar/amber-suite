"""The coordinator end to end on toy specialists (DOC4 A8 done-when; DOC3-overall §3.8).

Covers: a direct run, the follow-up depth rule (depth 2 refused as an open item), handoff gates
and re-call resume by request_id (F3), selective orchestration by size, a runtime call-graph
cycle, the controls (pause/resume with no repeated step, deny_handoff, set_budget cap,
idempotency by command_id, roles, switch_profile), and `access` set by the coordinator only.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from typing import Any, Literal

import pytest

from amber.core.agent.budget import Budget, BudgetHandle
from amber.core.contract.envelope import Access, Envelope, Request
from amber.core.coordinator import ControlCommand, Coordinator
from amber.core.events import MemoryEventLog
from tests.integration.coordinator.harness import (
    OPERATOR,
    ToyWiring,
    coordinator,
    handoff,
    kinds,
    profile,
    request,
    tool_of,
    toy,
)

OP = ("operator",)


def run(coord: Coordinator, specialist: str, **kw: object) -> Envelope:
    return asyncio.run(
        coord.run(request(**kw), access=OPERATOR, specialist=specialist, tool=tool_of(specialist))  # type: ignore[arg-type]
    )


def node_steps(log: MemoryEventLog, run_id: str) -> Counter[str]:
    return Counter(
        e.payload["idempotency_key"] for e in log.list(run_id) if e.kind == "step.started"
    )


def pending_handoff(env: Envelope) -> str:
    (item,) = [o for o in env.open_items if o.reason_code == "POLICY_DECISION_NEEDED"]
    return item.needed.rsplit(" ", 1)[-1]


# --- a direct run ---------------------------------------------------------------------------------


def test_a_direct_tool_call_runs_one_node_and_streams_events() -> None:
    bl = toy("bid_leveling")
    coord, log = coordinator(bl)
    env = run(coord, "bid_leveling")
    assert env.status == "complete", env.errors
    assert env.specialist.id == "bid_leveling"
    assert [f.type for f in env.findings] == ["toy_value"]
    assert env.handoff_requests == []
    seen = kinds(log, env.run.run_id)
    assert seen[:2] == ["run.planned", "run.started"]
    assert seen[-1] == "run.finished"
    assert "finding.emitted" in seen
    state = coord.state(env.run.run_id)
    assert state["status"] == "complete"
    (node,) = state["nodes"].values()
    assert node["status"] == "complete"
    assert node["steps_finished"] == 4  # list, read, cite, claim
    assert coord.result(env.result_id) == env


def test_specialist_runs_charge_one_shared_turn_budget() -> None:
    async def exercise() -> None:
        bid = toy("bid_leveling")
        wiring = ToyWiring()
        coord, _ = coordinator(bid, wiring=wiring)
        budget = BudgetHandle(
            Budget(tools=6, tokens=10_000, cost=None, wall_ms=10_000), clock=wiring.clock
        )
        for request_id in ("REQ-ONE", "REQ-TWO"):
            env = await coord.run(
                request(request_id=request_id),
                access=OPERATOR,
                tool=tool_of("bid_leveling"),
                specialist="bid_leveling",
                turn_budget=budget,
            )
            assert env.status == "complete"
        assert len(bid.contexts) == 2
        assert budget.used().tools == 6
        assert budget.exhausted

    asyncio.run(exercise())


def test_cancelled_start_does_not_leave_a_background_run(monkeypatch: pytest.MonkeyPatch) -> None:
    async def exercise() -> None:
        bid = toy("bid_leveling")
        coord, _ = coordinator(bid)
        entered = asyncio.Event()
        cancelled = asyncio.Event()

        async def pending_run(*args: object, **kwargs: object) -> Envelope:
            entered.set()
            try:
                await asyncio.Future[None]()
            finally:
                cancelled.set()
            raise AssertionError("test run should have been cancelled")

        monkeypatch.setattr(coord, "run", pending_run)
        starter = asyncio.create_task(
            coord.start_run(
                request(), access=OPERATOR, tool=tool_of("bid_leveling"), specialist="bid_leveling"
            )
        )
        await entered.wait()
        starter.cancel()
        await asyncio.gather(starter, return_exceptions=True)
        assert cancelled.is_set()
        assert not bid.contexts

    asyncio.run(exercise())


def test_the_coordinator_sets_access_whatever_the_caller_sent() -> None:
    bl = toy("bid_leveling")
    coord, _ = coordinator(bl)
    forged = Access(roles=["admin"], price_view=True)
    env = run(coord, "bid_leveling", access=forged)
    assert env.status == "complete"
    (ctx,) = bl.contexts
    assert ctx.access == OPERATOR
    assert ctx.request.access == OPERATOR
    assert ctx.depth == 0
    assert ctx.follow_up_parent is None


def test_a_request_for_another_profile_is_blocked() -> None:
    coord, _ = coordinator(toy("bid_leveling"))
    env = run(coord, "bid_leveling", deployment_profile_id="private")
    assert env.status == "blocked"
    assert env.errors[0].code == "POLICY_BLOCKED"


# --- follow-ups and depth -------------------------------------------------------------------------


def test_follow_up_child_run_and_depth_two_refused() -> None:
    """compliance -> product_discovery as a follow-up (operator-gated); inside the child,
    product_discovery asks for another follow-up: refused as an open item (R10)."""
    pd = toy(
        "product_discovery",
        handoffs=[handoff("lead_time_prediction", mode="follow_up", reason="PD-HO-3")],
    )
    lt = toy("lead_time_prediction")
    comp = toy(
        "spec_submittal_compliance",
        handoffs=[handoff("product_discovery", mode="follow_up", reason="SC-HO-2")],
    )
    coord, log = coordinator(comp, pd, lt)

    first = run(coord, "spec_submittal_compliance")
    assert first.status == "needs_human"  # every follow-up is operator-gated
    hid = pending_handoff(first)
    assert pd.contexts == []

    result = asyncio.run(
        coord.control(
            ControlCommand(command_id="C-1", command="approve_handoff", args={"handoff_id": hid}),
            actor="human:op",
            roles=OP,
        )
    )
    assert result.state == "applied"

    second = run(coord, "spec_submittal_compliance")
    # the compliance node is not repeated
    assert len(comp.contexts) == 1
    (child,) = pd.contexts
    assert child.depth == 1
    assert child.follow_up_parent == "spec_submittal_compliance"
    assert child.request.caller == "spec_submittal_compliance"
    assert child.request.correlation_id != "COR-1"
    assert child.request.request_id != "REQ-1"
    # depth 2 refused: lead_time never ran; an open item names the refusal
    assert lt.contexts == []
    refused = [o for o in second.open_items if "depth 2" in o.needed]
    assert len(refused) == 1
    assert refused[0].from_role == "product_discovery"
    assert second.status == "complete"
    # the child run has its own stream, linked to the parent
    child_runs = {e.run_id for e in log.all() if e.parent_run_id == second.run.run_id}
    assert len(child_runs) == 1
    (child_run,) = child_runs
    assert kinds(log, child_run)[-1] == "run.finished"


# --- gates, deny, re-call -------------------------------------------------------------------------


def test_continue_released_chat_handoffs_reuses_the_original_request() -> None:
    lt = toy("lead_time_prediction")
    bl = toy(
        "bid_leveling",
        handoffs=[
            handoff("lead_time_prediction", reason="BL-HO-2", label=label)
            for label in ("quote-a", "quote-b", "quote-c")
        ],
    )
    coord, _ = coordinator(bl, lt)
    result = run(coord, "bid_leveling", size_hint="large")
    gates = [item.needed.rsplit(" ", 1)[-1] for item in result.open_items]
    assert len(gates) == 3
    assert not lt.contexts
    for gate in gates:
        verdict = asyncio.run(
            coord.control(
                ControlCommand(
                    command_id=f"C-{gate}", command="approve_handoff", args={"handoff_id": gate}
                ),
                actor="amber",
                roles=OP,
            )
        )
        assert verdict.state == "applied"
        assert verdict.detail["live"] is False
        result = asyncio.run(coord.continue_handoff(gate, actor="amber", access=OPERATOR))
    assert result.request_id == "REQ-1"
    assert result.status == "complete"
    assert len(lt.contexts) == 3
    assert len(bl.contexts) == 1
    asyncio.run(coord.continue_handoff(gates[-1], actor="amber", access=OPERATOR))
    assert len(lt.contexts) == 3


@pytest.mark.parametrize(
    ("command", "expired"),
    [
        (None, False),
        ("approve_handoff", False),
        ("deny_handoff", False),
        ("approve_handoff", True),
        ("deny_handoff", True),
    ],
)
def test_timed_chat_handoff_decision_is_applied_once(
    monkeypatch: pytest.MonkeyPatch,
    command: Literal["approve_handoff", "deny_handoff"] | None,
    expired: bool,
) -> None:
    from amber.core.coordinator import scheduler

    monkeypatch.setattr(scheduler, "HANDOFF_REVIEW_SECONDS", 0 if command is None else 5)

    async def exercise() -> None:
        lt = toy("lead_time_prediction")
        bl = toy("bid_leveling", handoffs=[handoff("lead_time_prediction", reason="BL-HO-2")])
        wiring = ToyWiring()
        coord, log = coordinator(bl, lt, wiring=wiring)
        budget = BudgetHandle(Budget(20, 10_000, None, 30_000), clock=wiring.clock)
        rid, task = await coord.start_run(
            request(size_hint="large"),
            access=OPERATOR,
            tool=tool_of("bid_leveling"),
            specialist="bid_leveling",
            turn_budget=budget,
        )
        events = []
        for _ in range(100):
            events = [e for e in log.list(rid) if e.kind == "handoff.requested"]
            if events:
                break
            await asyncio.sleep(0)
        assert len(events) == 1
        hid = events[0].payload["handoff_id"]
        assert isinstance(hid, str)
        if command is not None:
            if expired:
                live = coord.live(rid)
                assert live is not None
                live.gates[hid].release_at = asyncio.get_running_loop().time() - 1
            verdict = await coord.control(
                ControlCommand(command=command, command_id="C-DECIDE", args={"handoff_id": hid}),
                actor="amber",
                roles=OP,
            )
            assert verdict.state == ("rejected" if expired else "applied")
        await asyncio.wait_for(task, timeout=2)
        duplicate = await coord.control(
            ControlCommand(
                command="approve_handoff", command_id="C-REPEAT", args={"handoff_id": hid}
            ),
            actor="amber",
            roles=OP,
        )
        assert duplicate.state == "rejected"
        assert len(lt.contexts) == (0 if command == "deny_handoff" and not expired else 1)
        assert len(bl.contexts) == 1
        scheduled = [e for e in log.list(rid) if e.kind == "handoff.scheduled"]
        denied = [e for e in log.list(rid) if e.kind == "handoff.denied"]
        if command == "deny_handoff" and not expired:
            assert len(denied) == 1
            assert denied[0].payload.get("decision_source") == "operator"
        else:
            assert len(scheduled) == 1
            expected_src = "automatic" if (command is None or expired) else "operator"
            assert scheduled[0].payload.get("decision_source") == expected_src

    asyncio.run(exercise())


def test_deny_handoff_stops_it() -> None:
    lt = toy("lead_time_prediction")
    bl = toy("bid_leveling", handoffs=[handoff("lead_time_prediction", reason="BL-HO-2")])
    coord, log = coordinator(bl, lt)
    first = run(coord, "bid_leveling", size_hint="large")  # Large: gated
    hid = pending_handoff(first)
    denied = asyncio.run(
        coord.control(
            ControlCommand(command_id="C-D", command="deny_handoff", args={"handoff_id": hid}),
            actor="human:op",
            roles=OP,
        )
    )
    assert denied.state == "applied"
    second = run(coord, "bid_leveling", size_hint="large")
    assert lt.contexts == []
    assert len(bl.contexts) == 1
    assert second.status == "complete"
    assert any(c.check_id == "HANDOFF_DENIED" for c in second.checks_run)
    assert "handoff.denied" in kinds(log, second.run.run_id)
    # a second verdict on the same handoff is refused
    again = asyncio.run(
        coord.control(
            ControlCommand(command_id="C-A", command="approve_handoff", args={"handoff_id": hid}),
            actor="human:op",
            roles=OP,
        )
    )
    assert again.state == "rejected"


def test_auto_gate_schedules_same_run_handoffs_on_medium() -> None:
    lt = toy("lead_time_prediction")
    bl = toy("bid_leveling", handoffs=[handoff("lead_time_prediction", reason="BL-HO-2")])
    coord, _ = coordinator(bl, lt)
    env = run(coord, "bid_leveling", size_hint="medium")
    assert env.status == "complete"
    assert len(lt.contexts) == 1
    assert env.summary.startswith("2 specialist run(s)")
    assert len(env.findings) == 1  # both toys cite the same page: one finding, deduplicated
    state = coord.state(env.run.run_id)
    assert [e["kind"] for e in state["edges"]] == ["handoff"]
    assert {h["state"] for h in state["handoffs"].values()} == {"scheduled"}


def test_small_plans_run_one_specialist() -> None:
    lt = toy("lead_time_prediction")
    bl = toy("bid_leveling", handoffs=[handoff("lead_time_prediction", reason="BL-HO-2")])
    coord, _ = coordinator(bl, lt)
    env = run(coord, "bid_leveling", size_hint="small")
    assert lt.contexts == []
    assert any("at most 1 specialist" in o.needed for o in env.open_items)


def test_a_runtime_call_graph_cycle_becomes_an_open_item() -> None:
    lt = toy(
        "lead_time_prediction", handoffs=[handoff("bid_leveling", reason="LT-HO-1", label="back")]
    )
    bl = toy("bid_leveling", handoffs=[handoff("lead_time_prediction", reason="BL-HO-2")])
    coord, _ = coordinator(bl, lt)
    env = run(coord, "bid_leveling", size_hint="medium")
    assert len(bl.contexts) == 1
    assert len(lt.contexts) == 1
    assert any(c.check_id == "CYCLE_REJECTED" and c.result == "fail" for c in env.checks_run)
    assert any("cycle" in o.needed for o in env.open_items)


def test_a_leaf_handoff_is_dropped_and_logged() -> None:
    rv = toy("reviewer_challenger", handoffs=[handoff("bid_leveling", reason="RV-HO-1")])
    bl = toy("bid_leveling")
    coord, _ = coordinator(rv, bl)
    env = run(coord, "reviewer_challenger", size_hint="medium")
    assert bl.contexts == []
    assert any(c.check_id == "HANDOFF_DROPPED" for c in env.checks_run)


# --- controls -------------------------------------------------------------------------------------


async def _paused_run() -> tuple[Coordinator, MemoryEventLog, Envelope, list[str], type]:
    hold = asyncio.Event()
    lt = toy("lead_time_prediction")
    bl = toy(
        "bid_leveling", handoffs=[handoff("lead_time_prediction", reason="BL-HO-2")], hold=hold
    )
    coord, log = coordinator(bl, lt)
    task = asyncio.create_task(
        coord.run(
            request(size_hint="medium"),
            access=OPERATOR,
            specialist="bid_leveling",
            tool=tool_of("bid_leveling"),
        )
    )
    await bl.in_flight.wait()
    (run_id,) = [
        r for r in log.events if r.startswith("RUN-") and log.events[r][0].parent_run_id is None
    ]
    paused = await coord.control(
        ControlCommand(command_id="P-1", command="pause_run", run_id=run_id),
        actor="human:op",
        roles=OP,
    )
    assert paused.state == "applied"
    hold.set()  # the in-flight node finishes while paused
    for _ in range(50):
        await asyncio.sleep(0)
    observed: list[str] = []
    # paused: bid_leveling finished, lead_time has not started
    assert len(bl.contexts) == 1
    assert lt.contexts == []
    observed.append("held while paused")
    resumed = await coord.control(
        ControlCommand(command_id="R-1", command="resume_run", run_id=run_id),
        actor="human:op",
        roles=OP,
    )
    assert resumed.state == "applied"
    env = await task
    assert len(lt.contexts) == 1
    return coord, log, env, observed, bl


def test_pause_and_resume_without_repeated_steps() -> None:
    coord, log, env, observed, _ = asyncio.run(_paused_run())
    assert observed == ["held while paused"]
    assert env.status == "complete"
    steps = node_steps(log, env.run.run_id)
    assert steps
    assert max(steps.values()) == 1, steps
    seen = kinds(log, env.run.run_id)
    assert seen.index("run.paused") < seen.index("run.resumed")
    state = coord.state(env.run.run_id)
    assert state["paused"] is False
    assert {c["state"] for c in state["controls"].values()} == {"applied"}


def test_set_budget_is_capped_at_the_profile_maximum() -> None:
    async def scenario() -> None:
        hold = asyncio.Event()
        bl = toy("bid_leveling", hold=hold)
        coord, log = coordinator(bl)
        task = asyncio.create_task(
            coord.run(
                request(size_hint="medium"),
                access=OPERATOR,
                specialist="bid_leveling",
                tool=tool_of("bid_leveling"),
            )
        )
        await bl.in_flight.wait()
        (run_id,) = list(log.events)
        result = await coord.control(
            ControlCommand(
                command_id="B-1",
                command="set_budget",
                run_id=run_id,
                args={"tools": 500, "tokens": 5},
            ),
            actor="human:op",
            roles=OP,
        )
        assert result.state == "applied"
        assert result.detail == {"tools": 30, "tokens": 5, "capped": True}  # medium max is 30
        (ctx,) = bl.contexts or [None]  # post_core has not run yet
        assert ctx is None
        live = coord.live(run_id)
        assert live is not None
        (handle,) = live.budgets.values()
        assert handle.caps.tools == 30
        assert handle.caps.tokens == 5
        hold.set()
        env = await task
        assert "budget.changed" in kinds(log, env.run.run_id)
        lower = await coord.control(
            ControlCommand(
                command_id="B-2", command="set_budget", run_id=run_id, args={"tools": 3}
            ),
            actor="human:op",
            roles=OP,
        )
        assert lower.state == "rejected"  # the run has finished

    asyncio.run(scenario())


def test_controls_are_idempotent_by_command_id_and_need_the_operator_role() -> None:
    async def scenario() -> None:
        hold = asyncio.Event()
        bl = toy("bid_leveling", hold=hold)
        coord, log = coordinator(bl)
        task = asyncio.create_task(
            coord.run(
                request(), access=OPERATOR, specialist="bid_leveling", tool=tool_of("bid_leveling")
            )
        )
        await bl.in_flight.wait()
        (run_id,) = list(log.events)
        cmd = ControlCommand(command_id="P-9", command="pause_run", run_id=run_id)
        first = await coord.control(cmd, actor="human:op", roles=OP)
        before = len(log.list(run_id))
        again = await coord.control(cmd, actor="human:op", roles=OP)
        assert again == first
        assert len(log.list(run_id)) == before  # no new event
        viewer = await coord.control(
            ControlCommand(command_id="R-9", command="resume_run", run_id=run_id),
            actor="human:v",
            roles=("viewer",),
        )
        assert viewer.state == "rejected"
        assert "operator" in (viewer.reason or "")
        await coord.control(
            ControlCommand(command_id="R-10", command="resume_run", run_id=run_id),
            actor="human:op",
            roles=OP,
        )
        hold.set()
        await task

    asyncio.run(scenario())


def test_switch_profile_affects_new_runs_and_guards_leaving_private() -> None:
    wiring = ToyWiring()
    wiring.profiles["hybrid"] = profile(pid="hybrid", kind="hybrid")
    coord, _ = coordinator(toy("bid_leveling"), wiring=wiring, active_profile="private")

    def switch(cid: str, **args: str) -> str:
        r = asyncio.run(
            coord.control(
                ControlCommand(command_id=cid, command="switch_profile", args=args),
                actor="human:op",
                roles=OP,
            )
        )
        return r.state

    assert switch("S-1", profile_id="cloud") == "rejected"  # typed confirmation missing
    assert switch("S-2", profile_id="cloud", confirm="cloud") == "rejected"  # bare id (PD-22)
    assert coord.active_profile == "private"
    assert switch("S-3", profile_id="cloud", confirm="SWITCH cloud") == "applied"
    assert coord.active_profile == "cloud"
    assert switch("S-4", profile_id="nope") == "rejected"
    env = run(coord, "bid_leveling")
    assert env.status == "complete"
    assert env.run.profile_hash == "c" * 64


# --- review fixes -----------------------------------------------------------------------------


def test_concurrent_calls_with_one_request_id_run_each_node_once() -> None:
    bl = toy("bid_leveling")
    coord, _ = coordinator(bl)

    async def both() -> list[Envelope]:
        call = lambda: coord.run(  # noqa: E731
            request(), access=OPERATOR, specialist="bid_leveling", tool=tool_of("bid_leveling")
        )
        return list(await asyncio.gather(call(), call()))

    first, second = asyncio.run(both())
    assert len(bl.contexts) == 1
    assert first.status == second.status == "complete"


def test_a_gated_handoff_inside_a_follow_up_child_resumes_on_re_call() -> None:
    lt = toy("lead_time_prediction")
    pd = toy(
        "product_discovery",
        handoffs=[handoff("lead_time_prediction", reason="PD-HO-3")],
        size_default="medium",  # a Small child would refuse a second specialist outright
    )
    comp = toy(
        "spec_submittal_compliance",
        handoffs=[handoff("product_discovery", mode="follow_up", reason="SC-HO-2")],
    )
    wiring = ToyWiring()
    wiring.profiles["cloud"] = profile(gate="operator")
    coord, _ = coordinator(comp, pd, lt, wiring=wiring)

    def approve(env: Envelope, cid: str) -> None:
        hid = pending_handoff(env)
        result = asyncio.run(
            coord.control(
                ControlCommand(command_id=cid, command="approve_handoff", args={"handoff_id": hid}),
                actor="human:op",
                roles=OP,
            )
        )
        assert result.state == "applied"

    first = run(coord, "spec_submittal_compliance")
    approve(first, "A-1")
    second = run(coord, "spec_submittal_compliance")
    assert len(pd.contexts) == 1
    assert lt.contexts == []
    # the child's gate: the open item names the request the caller actually sent
    (gate,) = [o for o in second.open_items if o.reason_code == "POLICY_DECISION_NEEDED"]
    assert "request REQ-1" in gate.question
    approve(second, "A-2")
    third = run(coord, "spec_submittal_compliance")
    assert len(lt.contexts) == 1
    assert len(pd.contexts) == 1  # the child's completed node is replayed, not re-run
    assert len(comp.contexts) == 1
    assert third.status == "complete"


def test_bad_set_budget_args_are_rejected_and_ids_cannot_be_squatted() -> None:
    async def scenario() -> None:
        hold = asyncio.Event()
        bl = toy("bid_leveling", hold=hold)
        coord, log = coordinator(bl)
        task = asyncio.create_task(
            coord.run(
                request(), access=OPERATOR, specialist="bid_leveling", tool=tool_of("bid_leveling")
            )
        )
        await bl.in_flight.wait()
        (run_id,) = list(log.events)
        bad = await coord.control(
            ControlCommand(
                command_id="B-X", command="set_budget", run_id=run_id, args={"tools": "many"}
            ),
            actor="human:op",
            roles=OP,
        )
        assert bad.state == "rejected"
        squat = ControlCommand(command_id="P-SQ", command="pause_run", run_id=run_id)
        refused = await coord.control(squat, actor="caller:x", roles=("caller",))
        assert refused.state == "rejected"
        real = await coord.control(squat, actor="human:op", roles=OP)
        assert real.state == "applied"
        await coord.control(
            ControlCommand(command_id="R-SQ", command="resume_run", run_id=run_id),
            actor="human:op",
            roles=OP,
        )
        hold.set()
        await task
        assert kinds(log, run_id).count("control.rejected") == 2

    asyncio.run(scenario())


def test_a_price_view_result_is_refused_to_a_reader_without_it() -> None:
    import pytest

    from amber.core.coordinator.api import ResultAccessDenied

    coord, _ = coordinator(toy("bid_leveling"))
    priced = Access(roles=["estimator"], price_view=True)
    env = asyncio.run(
        coord.run(request(), access=priced, specialist="bid_leveling", tool=tool_of("bid_leveling"))
    )
    assert coord.result(env.result_id, priced) == env
    with pytest.raises(ResultAccessDenied):
        coord.result(env.result_id, Access(roles=["viewer"], price_view=False))


def test_budgeted_run_preserves_size_depth_leaf_and_preserves_findings_on_exhaustion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from amber.core.coordinator import scheduler

    monkeypatch.setattr(scheduler, "HANDOFF_REVIEW_SECONDS", 0)

    async def scenario() -> None:
        # Depth-1 nested follow-up + parent_run_id/parent_node_id tracking + depth-2 refused
        lt = toy("lead_time_prediction")
        pd = toy(
            "product_discovery",
            handoffs=[handoff("lead_time_prediction", mode="follow_up", reason="PD-HO-1")],
        )
        comp = toy(
            "spec_submittal_compliance",
            handoffs=[handoff("product_discovery", mode="follow_up", reason="SC-HO-1")],
        )
        wiring = ToyWiring()
        coord, log = coordinator(comp, pd, lt, wiring=wiring)
        shared_budget = BudgetHandle(Budget(50, 20_000, None, 30_000), clock=wiring.clock)
        rid, task = await coord.start_run(
            request(size_hint="large"),
            access=OPERATOR,
            tool=tool_of("spec_submittal_compliance"),
            specialist="spec_submittal_compliance",
            turn_budget=shared_budget,
        )
        env = await asyncio.wait_for(task, timeout=3)
        assert len(comp.contexts) == 1
        assert len(pd.contexts) == 1
        assert len(lt.contexts) == 0  # R10 depth 2 refused even with shared turn_budget
        assert any("depth 2" in o.needed for o in env.open_items)
        assert env.status == "complete"
        children = coord.descendant_run_info(rid)
        assert len(children) == 1
        assert children[0]["parent_run_id"] == rid
        assert children[0]["parent_node_id"]
        # Re-calling same request id replays completed nodes without duplicate specialist runs
        _, replay_task = await coord.start_run(
            request(size_hint="large"),
            access=OPERATOR,
            tool=tool_of("spec_submittal_compliance"),
            specialist="spec_submittal_compliance",
            turn_budget=shared_budget,
        )
        replay_env = await asyncio.wait_for(replay_task, timeout=2)
        assert replay_env.status == "complete"
        assert len(comp.contexts) == 1
        assert len(pd.contexts) == 1
        assert len(lt.contexts) == 0
        assert log.list(rid)[0].run_id == rid

        # Small effort preserves MAX_SPECIALISTS["small"] == 1
        lt_small = toy("lead_time_prediction")
        bl_small = toy("bid_leveling", handoffs=[handoff("lead_time_prediction", reason="BL-HO-2")])
        coord_small, _ = coordinator(bl_small, lt_small, wiring=wiring)
        env_small = await coord_small.run(
            request(request_id="REQ-SMALL-LIMIT", size_hint="small"),
            access=OPERATOR,
            tool=tool_of("bid_leveling"),
            specialist="bid_leveling",
            turn_budget=BudgetHandle(Budget(20, 10_000, None, 30_000), clock=wiring.clock),
        )
        assert len(bl_small.contexts) == 1
        assert len(lt_small.contexts) == 0
        assert env_small.open_items

        # Budget exhaustion preserves partial status and emits BUDGET_EXHAUSTED
        lt2 = toy("lead_time_prediction")
        bl2 = toy("bid_leveling", handoffs=[handoff("lead_time_prediction", reason="BL-HO-2")])
        coord2, _ = coordinator(bl2, lt2, wiring=wiring)
        tight_budget = BudgetHandle(Budget(1, 1000, None, 30_000), clock=wiring.clock)
        tight_budget.charge(tools=1)
        env2 = await coord2.run(
            request(request_id="REQ-EXHAUST", size_hint="small"),
            access=OPERATOR,
            tool=tool_of("bid_leveling"),
            specialist="bid_leveling",
            turn_budget=tight_budget,
        )
        assert env2.status == "partial"
        assert len(bl2.contexts) == 0  # node never started when already exhausted
        assert any(c.check_id == "BUDGET_EXHAUSTED" for c in env2.checks_run)

    asyncio.run(scenario())


def test_answer_open_item_on_persisted_run_checks_scope_and_price_view() -> None:
    import hashlib

    from amber.core.contract.events import RunEvent
    from amber.core.contract.ids import canonical_json

    class _ScopedWiring(ToyWiring):
        def list_documents(self) -> list[dict[str, Any]]:
            return [
                {
                    "document_id": "DOC-SPEC",
                    "doc_type": "spec",
                    "scope_id": "PRJ-1",
                    "project_id": "PRJ-1",
                },
                {
                    "document_id": "DOC-BID",
                    "doc_type": "quote",
                    "scope_id": "PRJ-1",
                    "project_id": "PRJ-1",
                },
                {
                    "document_id": "DOC-OTHER",
                    "doc_type": "spec",
                    "scope_id": "PRJ-2",
                    "project_id": "PRJ-2",
                },
            ]

        def scopes(self, request: Request, access: Access) -> frozenset[str]:
            _ = access
            return frozenset({request.project_id})

    async def scenario() -> None:
        wiring = _ScopedWiring()
        coord, log = coordinator(toy("bid_leveling"), wiring=wiring)
        req = request(request_id="REQ-PERSIST").model_copy(update={"project_id": "PRJ-1"})
        env = await coord.run(
            req,
            access=Access(roles=["operator"], price_view=False),
            tool=tool_of("bid_leveling"),
            specialist="bid_leveling",
        )

        # Simulate restart / persisted log only (not in active self._runs)
        coord._runs.clear()  # pyright: ignore[reportPrivateUsage]
        coord._results.clear()  # pyright: ignore[reportPrivateUsage]
        rid = env.run.run_id
        payload: dict[str, Any] = {
            "open_item_id": "OI-PERSIST-1",
            "reason_code": "DOCUMENT_MISSING",
            "deadline": None,
            "answer_schema": {"document_id": {"type": "string", "minLength": 1}},
            "owner_role": "operator",
            "blocking": True,
            "finding_ids": [],
        }
        ev = RunEvent(
            event_id="EV-PERSIST-1",
            seq=len(log.list(rid)) + 1,
            run_id=rid,
            request_id=req.request_id,
            correlation_id=req.correlation_id,
            parent_run_id=None,
            span_id="SP-1",
            parent_span_id=None,
            node_id=None,
            edge_id=None,
            specialist=None,
            step_id=None,
            ts=wiring.clock.now(),
            kind="open_item.created",
            payload=payload,
            payload_hash=hashlib.sha256(canonical_json(payload).encode()).hexdigest(),
            actor="agent",
            scope_id="PRJ-1",
        )
        log.events[rid].append(ev)

        wrong_proj = await coord.answer_open_item(
            command_id="C-WRONG-PROJ",
            run_id=rid,
            open_item_id="OI-PERSIST-1",
            answer={"document_id": "DOC-OTHER"},
            actor="human:op",
            access=Access(roles=["operator"], price_view=True),
        )
        assert wrong_proj["state"] == "rejected"

        no_price = await coord.answer_open_item(
            command_id="C-NO-PRICE",
            run_id=rid,
            open_item_id="OI-PERSIST-1",
            answer={"document_id": "DOC-BID"},
            actor="human:op",
            access=Access(roles=["operator"], price_view=False),
        )
        assert no_price["state"] == "rejected"

        allowed = await coord.answer_open_item(
            command_id="C-ALLOWED",
            run_id=rid,
            open_item_id="OI-PERSIST-1",
            answer={"document_id": "DOC-SPEC"},
            actor="human:op",
            access=Access(roles=["operator"], price_view=False),
        )
        assert allowed["state"] == "applied"

    asyncio.run(scenario())
