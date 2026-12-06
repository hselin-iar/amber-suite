"""The coordinator's deployment seams (`core/coordinator/hooks.py`), driven with a recording
fake (DOC3-private_deployment §P.3.7, DOC4 line 44). `NoDeploymentHooks` behaviour is covered by
`test_coordinator.py`, which passes no hooks."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from typing import Any, cast

from amber.core.contract.base import SpecialistId
from amber.core.contract.envelope import Access, Envelope, ErrorItem, ModelRuntime, Request
from amber.core.contract.registries import ErrorCode
from amber.core.coordinator import ControlCommand, Coordinator
from amber.core.coordinator.hooks import NoDeploymentHooks, RunFacts, SwitchOutcome
from amber.core.events import MemoryEventLog
from amber.core.specialist import BaseSpecialist, EventHandle, RunContext
from tests.integration.coordinator.harness import (
    OPERATOR,
    ToyWiring,
    handoff,
    profile,
    request,
    tool_of,
    toy,
)

OP = ("operator",)
RUNTIME = ModelRuntime(location="LOCAL", provider="vllm", model="q", version="1")


class Recorder(NoDeploymentHooks):
    def __init__(self) -> None:
        self.admitted: list[str] = []
        self.entries: list[str | None] = []
        self.started: list[str] = []
        self.ended: list[str] = []
        self.events: dict[str, EventHandle | None] = {}
        self.narrowed: list[str] = []
        self.fact_calls: list[list[str]] = []
        self.refuse_admission: ErrorItem | None = None
        self.fail_end = False
        self.outcome: SwitchOutcome | None = None
        self.refuse: str | None = None
        self.switch_actors: list[str] = []

    def admit_run(
        self,
        request: Request,
        profile: Any,
        run_id: str,
        *,
        entry_specialist: str | None = None,
    ) -> ErrorItem | None:
        self.admitted.append(run_id)
        self.entries.append(entry_specialist)
        return self.refuse_admission

    def narrow_access(self, specialist: str, access: Access) -> Access:
        self.narrowed.append(specialist)
        if specialist == "bid_leveling":
            return access.model_copy(update={"price_view": False})
        return access

    def run_started(self, run_id: str, request: Request, events: EventHandle | None) -> None:
        self.started.append(run_id)
        self.events[run_id] = events

    async def run_ended(self, run_id: str) -> None:
        self.ended.append(run_id)
        if self.fail_end:
            raise RuntimeError("egress.decision event was not written")

    def run_facts(self, run_ids: Sequence[str]) -> RunFacts:
        self.fact_calls.append(list(run_ids))
        return RunFacts(
            egress_log_ref=f"egresslog:1-{len(run_ids)}",
            weights_sha256="a" * 64,
            model_runtime=RUNTIME,
        )

    def refuse_control(self, cmd: ControlCommand, actor: str) -> str | None:
        return self.refuse

    async def switch_profile(self, args: Mapping[str, Any], actor: str) -> SwitchOutcome | None:
        self.switch_actors.append(actor)
        return self.outcome


def build(
    hooks: Recorder,
    *specialists: type[BaseSpecialist],
    wiring: ToyWiring | None = None,
    active_profile: str = "cloud",
) -> Coordinator:
    return Coordinator(
        wiring or ToyWiring(),
        log=MemoryEventLog(),
        active_profile=active_profile,
        registry={s.id: s for s in specialists},
        hooks=hooks,
    )


def run(coord: Coordinator, specialist: str = "bid_leveling") -> Envelope:
    return asyncio.run(
        coord.run(request(), access=OPERATOR, specialist=specialist, tool=tool_of(specialist))
    )


def control(coord: Coordinator, command_id: str, command: str, **args: str) -> Any:
    return asyncio.run(
        coord.control(
            ControlCommand(command_id=command_id, command=command, args=args),  # type: ignore[arg-type]
            actor="human:op",
            roles=OP,
        )
    )


def test_an_admission_refusal_blocks_the_run_before_any_node() -> None:
    hooks = Recorder()
    hooks.refuse_admission = ErrorItem(
        code=ErrorCode.POLICY_BLOCKED, message="PD-15", field=None, retryable=False
    )
    bl = toy("bid_leveling")
    env = run(build(hooks, bl))
    assert hooks.admitted == [env.run.run_id]
    assert env.status == "blocked"
    assert bl.contexts == []
    assert hooks.started == hooks.ended == []


def test_admit_run_is_told_the_specialist_the_run_enters_through() -> None:
    hooks = Recorder()
    run(build(hooks, toy("bid_leveling")))
    assert hooks.entries == ["bid_leveling"]


def test_every_run_id_is_started_and_ended_and_nodes_are_narrowed_and_stamped() -> None:
    hooks = Recorder()
    bl = toy("bid_leveling", handoffs=[handoff("lead_time_prediction", reason="BL-HO-2")])
    lt = toy("lead_time_prediction")
    reviewer = toy("reviewer_challenger", tool="reviewer.review_findings")
    wiring = ToyWiring()
    wiring.profiles["cloud"] = profile(gate="auto")
    coord = build(hooks, bl, lt, reviewer, wiring=wiring)
    env = asyncio.run(
        coord.run(
            request(size_hint="medium"),
            access=Access(roles=["operator", "estimator"], price_view=True),
            specialist="bid_leveling",
            tool=tool_of("bid_leveling"),
        )
    )

    node_runs = {bl.contexts[-1].run_id, lt.contexts[-1].run_id}
    assert sorted(hooks.started) == sorted(hooks.ended)
    assert hooks.started[0] == env.run.run_id
    # root, both nodes and the reviewer rule-pack context
    assert node_runs < set(hooks.started)
    assert len(hooks.started) == 4
    assert all(hooks.events[r] is not None for r in hooks.started)
    # each node gets its own specialist's narrowing, and no other's
    assert bl.contexts[-1].access.price_view is False
    assert lt.contexts[-1].access.price_view is True
    assert {"bid_leveling", "lead_time_prediction", "reviewer_challenger"} <= set(hooks.narrowed)
    # facts: one call per node with its own id, then the package over every run id
    assert [r for r in hooks.fact_calls[:-1] if len(r) == 1] == hooks.fact_calls[:-1]
    assert set(hooks.fact_calls[-1]) == set(hooks.started)
    assert env.run.egress_log_ref == "egresslog:1-4"
    assert env.run.weights_sha256 == "a" * 64
    assert env.model_runtime == RUNTIME


def test_a_failing_node_still_ends_its_run() -> None:
    class Broken(ToyWiring):
        def context(self, *, specialist_id: SpecialistId, **kw: Any) -> RunContext:
            raise RuntimeError("wiring broke")

    hooks = Recorder()
    env = run(build(hooks, toy("bid_leveling"), wiring=Broken()))
    assert env.status == "error"
    assert len(hooks.started) == 2
    assert sorted(hooks.started) == sorted(hooks.ended)


def test_a_run_end_failure_is_on_the_package_and_does_not_break_the_request() -> None:
    hooks = Recorder()
    hooks.fail_end = True
    bl = toy("bid_leveling")
    env = run(build(hooks, bl))
    assert env.status == "error"
    lost = [e for e in env.errors if "egress.decision event was not written" in e.message]
    assert lost  # surfaced, never dropped
    assert len(bl.contexts) == 1


def test_a_replayed_node_stays_in_the_package_facts() -> None:
    hooks = Recorder()
    bl = toy("bid_leveling")
    coord = build(hooks, bl)
    run(coord)
    node_run = bl.contexts[-1].run_id
    hooks.fact_calls.clear()
    run(coord)
    assert len(bl.contexts) == 1  # replayed, not run again
    assert node_run in hooks.fact_calls[-1]


def test_a_follow_up_child_run_is_started_and_ended() -> None:
    hooks = Recorder()
    pd = toy("product_discovery")
    comp = toy(
        "spec_submittal_compliance",
        handoffs=[handoff("product_discovery", mode="follow_up", reason="SC-HO-2")],
    )
    coord = build(hooks, comp, pd)
    first = run(coord, "spec_submittal_compliance")
    (gate,) = [o for o in first.open_items if o.reason_code == "POLICY_DECISION_NEEDED"]
    hid = gate.needed.rsplit(" ", 1)[-1]
    assert control(coord, "C-1", "approve_handoff", handoff_id=hid).state == "applied"
    hooks.started.clear()
    hooks.ended.clear()
    run(coord, "spec_submittal_compliance")
    child = pd.contexts[-1].run_id
    assert child in hooks.started
    assert sorted(hooks.started) == sorted(hooks.ended)
    # parent root, child root and the child's node
    assert len(hooks.started) == 3


def test_a_refused_control_is_rejected_and_not_applied() -> None:
    hooks = Recorder()
    hooks.refuse = "PD-9: policy cannot be edited at run time"
    coord = build(hooks, toy("bid_leveling"), active_profile="private")
    result = control(coord, "S-1", "switch_profile", profile_id="cloud", confirm="SWITCH cloud")
    assert result.state == "rejected"
    assert "PD-9" in (result.reason or "")
    assert hooks.switch_actors == []
    assert coord.active_profile == "private"


def test_a_deployment_switch_returns_its_detail_and_keeps_the_active_profile() -> None:
    hooks = Recorder()
    hooks.outcome = SwitchOutcome(detail={"state": "awaiting_host_restart"})
    coord = build(hooks, toy("bid_leveling"), active_profile="private")
    result = control(coord, "S-1", "switch_profile", profile_id="cloud")
    assert result.state == "applied"
    assert result.detail["state"] == "awaiting_host_restart"
    assert hooks.switch_actors == ["human:op"]
    assert coord.active_profile == "private"

    hooks.outcome = SwitchOutcome(refusal="PD-22: check_profile is not green")
    refused = control(coord, "S-2", "switch_profile", profile_id="cloud")
    assert refused.state == "rejected"
    assert "PD-22" in (refused.reason or "")

    hooks.outcome = None  # not handled: the A8 in-process switch
    assert control(
        coord, "S-3", "switch_profile", profile_id="cloud", confirm="SWITCH cloud"
    ).state == ("applied")
    assert coord.active_profile == "cloud"


def test_active_runs_counts_unfinished_runs() -> None:
    async def scenario() -> None:
        hold = asyncio.Event()
        bl = toy("bid_leveling", hold=hold)
        coord = build(Recorder(), bl)
        assert coord.active_runs == 0
        task = asyncio.create_task(
            coord.run(
                request(), access=OPERATOR, specialist="bid_leveling", tool=tool_of("bid_leveling")
            )
        )
        await asyncio.wait_for(bl.in_flight.wait(), 5)
        assert coord.active_runs == 1
        hold.set()
        await task
        assert coord.active_runs == 0

    asyncio.run(scenario())


def test_a_refused_node_does_not_run_and_blocks_the_package() -> None:
    class NoTarget(Recorder):
        def admit_node(
            self, request: Request, profile: Any, specialist: str, tool: str, run_id: str
        ) -> ErrorItem | None:
            if specialist != "lead_time_prediction":
                return None
            return ErrorItem(
                code=ErrorCode.POLICY_BLOCKED, message="PD-20", field=None, retryable=False
            )

    bl = toy("bid_leveling", handoffs=[handoff("lead_time_prediction", reason="BL-HO-2")])
    lt = toy("lead_time_prediction")
    wiring = ToyWiring()
    wiring.profiles["cloud"] = profile(gate="auto")
    coord = build(NoTarget(), bl, lt, wiring=wiring)
    env = asyncio.run(
        coord.run(
            request(size_hint="medium"),
            access=OPERATOR,
            specialist="bid_leveling",
            tool=tool_of("bid_leveling"),
        )
    )
    assert len(bl.contexts) == 1
    assert lt.contexts == []
    assert env.status == "blocked"
    assert [e.message for e in env.errors] == ["PD-20"]


def _approved_follow_up(hooks: Recorder) -> tuple[Coordinator, type[Any]]:
    """A coordinator whose parent run has an approved, not yet started follow-up child."""
    child = toy("product_discovery")
    comp = toy(
        "spec_submittal_compliance",
        handoffs=[handoff("product_discovery", mode="follow_up", reason="SC-HO-2")],
    )
    coord = build(hooks, comp, child)
    first = run(coord, "spec_submittal_compliance")
    (gate,) = [o for o in first.open_items if o.reason_code == "POLICY_DECISION_NEEDED"]
    hid = gate.needed.rsplit(" ", 1)[-1]
    assert control(coord, "C-1", "approve_handoff", handoff_id=hid).state == "applied"
    return coord, child


def test_a_childs_node_runs_are_in_the_parents_facts_also_on_replay() -> None:
    hooks = Recorder()
    coord, child = _approved_follow_up(hooks)
    run(coord, "spec_submittal_compliance")
    node_run = child.contexts[-1].run_id
    assert node_run in hooks.fact_calls[-1]  # the parent package's facts are asked last
    run(coord, "spec_submittal_compliance")  # the child replays from its own ledger
    assert len(child.contexts) == 1
    assert node_run in hooks.fact_calls[-1]


def test_a_follow_up_child_is_admitted_and_a_refusal_stops_it() -> None:
    class RefuseChild(Recorder):
        def admit_run(
            self,
            request: Request,
            profile: Any,
            run_id: str,
            *,
            entry_specialist: str | None = None,
        ) -> ErrorItem | None:
            self.admitted.append(run_id)
            self.entries.append(entry_specialist)
            if request.caller == "amber":
                return None
            return ErrorItem(
                code=ErrorCode.POLICY_BLOCKED, message="PD-15", field=None, retryable=False
            )

    hooks = RefuseChild()
    coord, child = _approved_follow_up(hooks)
    hooks.started.clear()
    env = run(coord, "spec_submittal_compliance")
    assert child.contexts == []
    assert env.status == "blocked"
    assert [e.message for e in env.errors] == ["PD-15"]
    assert not set(hooks.admitted[-1:]) & set(hooks.started)  # the child root never started
    assert hooks.entries[-1] == "product_discovery"  # the child run is told its own entry


class StuckSwitch(Recorder):
    def __init__(self) -> None:
        super().__init__()
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def switch_profile(self, args: Mapping[str, Any], actor: str) -> SwitchOutcome | None:
        self.switch_actors.append(actor)
        self.entered.set()
        await self.release.wait()
        return SwitchOutcome(detail={"state": "awaiting_host_restart"})


def test_a_control_waiting_on_a_stuck_switch_is_refused_and_the_holder_keeps_its_lock() -> None:
    hooks = StuckSwitch()
    coord = Coordinator(
        ToyWiring(),
        log=MemoryEventLog(),
        active_profile="private",
        registry={s.id: s for s in (toy("bid_leveling"),)},
        hooks=hooks,
        control_wait_s=0.05,
    )

    def cmd(command_id: str, command: str, **args: str) -> ControlCommand:
        return ControlCommand(command_id=command_id, command=command, args=args)  # type: ignore[arg-type]

    async def scenario() -> tuple[Any, Any, Any, Any]:
        holder = asyncio.create_task(
            coord.control(
                cmd("S-1", "switch_profile", profile_id="cloud"), actor="human:op", roles=OP
            )
        )
        await asyncio.wait_for(hooks.entered.wait(), timeout=5)
        waiter = await asyncio.wait_for(
            coord.control(
                cmd("S-2", "switch_profile", profile_id="cloud"), actor="human:op", roles=OP
            ),
            timeout=5,  # never reached with the fix: the control is refused at 0.05 s
        )
        still_held = coord._control_lock.locked()  # pyright: ignore[reportPrivateUsage]
        # a resend of the command in flight must not be announced as rejected: it may apply
        resend = await asyncio.wait_for(
            coord.control(
                cmd("S-1", "switch_profile", profile_id="cloud"), actor="human:op", roles=OP
            ),
            timeout=5,
        )
        assert "still being applied" in (resend.reason or "")
        events = cast("MemoryEventLog", coord.log).all()
        assert not [
            e for e in events if e.kind == "control.rejected" and e.payload["command_id"] == "S-1"
        ]
        hooks.release.set()
        first = await asyncio.wait_for(holder, timeout=5)
        # the refused command_id was not recorded: the same command runs once the lock is free
        retried = await asyncio.wait_for(
            coord.control(
                cmd("S-2", "switch_profile", profile_id="cloud"), actor="human:op", roles=OP
            ),
            timeout=5,
        )
        return waiter, still_held, first, retried

    waiter, still_held, first, retried = asyncio.run(scenario())
    assert waiter.state == "rejected"
    assert "control lock" in (waiter.reason or "")
    assert still_held is True  # another holder's lock is never released by the waiter
    assert first.state == "applied"
    assert retried.state == "applied"
    assert hooks.switch_actors == ["human:op", "human:op"]  # S-1 and the S-2 retry only
