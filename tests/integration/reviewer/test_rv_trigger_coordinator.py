"""The reviewer trigger inside the coordinator (DOC3-RC §P.3.6; A10 row 12): after the
producers finish, a Large run asks the reviewer about its triggered targets (here the TR-8 spot
check of the toy's verified-band finding); Small runs never do; `reviewer.enabled=false` sends
the targets to a person instead (A2); a re-call never runs the review twice nor re-applies its
effects; a failing review write or a broken spot-check rate never stops the run."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from decimal import Decimal
from typing import Any, ClassVar

import pytest

from amber.core.agent.pipeline import CoreOutcome
from amber.core.contract.base import SpecialistId, StrictModel
from amber.core.contract.envelope import Envelope
from amber.core.contract.finding import Confidence, Finding
from amber.core.contract.ids import finding_id, subject_key
from amber.core.contract.tasks.reviewer import ReviewFindingsTask
from amber.core.coordinator import Coordinator
from amber.core.specialist import BaseSpecialist, CorePlan, Phase, RunContext, ToolEntry
from tests.integration.coordinator import harness
from tests.integration.coordinator.harness import (
    OPERATOR,
    ToyWiring,
    coordinator,
    profile,
    request,
    tool_of,
    toy,
)
from tests.integration.reviewer.rv_model_harness import rulepack
from tests.integration.toy.toy import ToySpecialist


class FakeReviewer(ToySpecialist):
    """Stands in for the reviewer: records the completed task; reviews nothing."""

    id: ClassVar[SpecialistId] = "reviewer_challenger"
    tools: ClassVar[Mapping[str, ToolEntry]] = {
        "reviewer.review_findings": ToolEntry(
            ReviewFindingsTask, ("no_challenge_raised",), "medium", "Review findings (fake)."
        )
    }
    tasks: ClassVar[list[dict[str, Any]]] = []

    async def pre_core(self, tool: str, task: StrictModel, ctx: RunContext) -> Any:
        type(self).tasks.append(task.model_dump(mode="json"))
        return None

    def plan_core(self, ctx: RunContext) -> CorePlan:
        review = Phase(
            name="review",
            toolset_phase="review",
            prompt_ids=[],
            budget_share=Decimal(1),
            per_unit=True,
        )
        return CorePlan(phases=[review], units=[])  # an empty unit list is legal (§P.3.5)


def run_sc(coord: Coordinator, *, size: Any) -> Envelope:
    return asyncio.run(
        coord.run(
            request(size_hint=size),
            access=OPERATOR,
            specialist="spec_submittal_compliance",
            tool=tool_of("spec_submittal_compliance"),
        )
    )


def _fresh() -> type[FakeReviewer]:
    FakeReviewer.tasks = []
    return FakeReviewer


def test_large_run_asks_the_reviewer_after_the_producers() -> None:
    reviewer = _fresh()
    coord, _ = coordinator(toy("spec_submittal_compliance"), reviewer)
    env = run_sc(coord, size="large")
    assert env.status in ("complete", "needs_human"), env.errors
    (task,) = reviewer.tasks
    produced = [f.finding_id for f in env.findings if f.type == "toy_value"]
    assert task["target_finding_ids"] == produced
    assert task["trigger_codes"] == ["TR-8"]  # verified-band spot check, min one on Large
    assert task["rubric_version"] == "rc-rubric-0.3"
    assert task["round_no"] == 1
    # no review store wired in this harness: the coordinator says so instead of writing
    assert any(c.check_id == "RC-21" and c.result == "skipped" for c in env.checks_run)


def test_small_run_never_triggers_the_reviewer() -> None:
    reviewer = _fresh()
    coord, _ = coordinator(toy("spec_submittal_compliance"), reviewer)
    run_sc(coord, size="small")
    assert reviewer.tasks == []


def test_a_recall_replays_the_review_node() -> None:
    reviewer = _fresh()
    coord, _ = coordinator(toy("spec_submittal_compliance"), reviewer)
    run_sc(coord, size="large")
    run_sc(coord, size="large")
    assert len(reviewer.tasks) == 1  # same request id: the completed node is replayed (F3)


def test_reviewer_disabled_sends_targets_to_a_person() -> None:
    """A2: `reviewer.enabled=false` -> triggered targets become open items; the reviewer still
    runs its code-lane checks (10d), planning no model unit."""
    reviewer = _fresh()
    wiring = ToyWiring()
    wiring.profiles["cloud"] = profile().model_copy(update={"flags": {"reviewer.enabled": False}})
    coord, _ = coordinator(toy("spec_submittal_compliance"), reviewer, wiring=wiring)
    env = run_sc(coord, size="large")
    assert len(reviewer.tasks) == 1
    items = [o for o in env.open_items if o.reason_code == "REVIEW_CHALLENGE"]
    assert len(items) == 1
    assert items[0].finding_ids == [f.finding_id for f in env.findings]


class DisputingReviewer(FakeReviewer):
    """A reviewer that disputes every target it is asked about (RC-21 effect)."""

    def assemble(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> Envelope:
        env = super().assemble(tool, outcome, ctx)
        targets = [str(t) for t in ctx.request.task["target_finding_ids"]]
        subject = {"targets": targets}
        flag = Finding(
            finding_id=finding_id("cross_specialist_inconsistency", subject, []),
            subject_key=subject_key("review_target", subject),
            type="cross_specialist_inconsistency",
            statement="The targets disagree (fake).",
            severity="review",
            values=[],
            confidence=Confidence(
                band="low", kind="judgment", calibration="uncalibrated", method="fake"
            ),
            evidence_ids=[],
            target_finding_ids=targets,
        )
        return env.model_copy(update={"findings": [*env.findings, flag]})


class MemoryReviewStore:
    """The coordinator's review writes, in memory; `fail` makes every dispute write raise."""

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.dispute: dict[str, str] = {}
        self.writes = 0

    async def set_dispute_state(self, finding_id: str, state: Any) -> None:
        self.writes += 1
        if self.fail:
            raise RuntimeError("store write failed")
        self.dispute[finding_id] = state

    def open_links(self, target_finding_id: str) -> list[tuple[str, int]]:
        return []

    def link_state(self, review_finding_id: str, target_finding_id: str) -> Any:
        return None

    async def set_link_state(
        self, review_finding_id: str, target_finding_id: str, state: Any
    ) -> bool:
        return False

    async def dispute_if_open(self, review_finding_id: str, target_finding_id: str) -> bool:
        await self.set_dispute_state(target_finding_id, "disputed")
        return True

    def links(self, target_finding_id: str) -> list[Any]:
        return []

    async def settle_link(self, review_finding_id: str, target_finding_id: str, state: Any) -> bool:
        if not await self.set_link_state(review_finding_id, target_finding_id, state):
            return False
        if not self.open_links(target_finding_id):
            await self.set_dispute_state(target_finding_id, "resolved")
        return True


def _rules(settings: dict[str, Any]) -> Callable[[str], Any]:
    """`load_rulepack` for the wiring's run context, with reviewer rule values overridden."""
    return lambda _folder: rulepack(settings)


def _producer(n: int) -> type[BaseSpecialist]:
    """The compliance toy, emitting `n` verified-band findings instead of one."""
    base = toy("spec_submittal_compliance")

    class Many(base):
        def assemble(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> Envelope:
            env = super().assemble(tool, outcome, ctx)
            (first,) = env.findings
            extra = [
                first.model_copy(
                    update={"finding_id": finding_id("toy_value", {"n": i}, first.evidence_ids)}
                )
                for i in range(n - 1)
            ]
            return env.model_copy(update={"findings": [first, *extra]})

    return Many


def test_a_recall_does_not_reapply_review_effects() -> None:
    """W2: the replayed review node is not applied again, so a dispute a person resolved after
    the first call stays resolved."""
    DisputingReviewer.tasks = []
    store = MemoryReviewStore()
    coord, _ = coordinator(
        toy("spec_submittal_compliance"), DisputingReviewer, review_store=lambda _s: store
    )
    first = run_sc(coord, size="large")
    (target,) = [f.finding_id for f in first.findings if f.type == "toy_value"]
    assert store.dispute == {target: "disputed"}
    store.dispute[target] = "resolved"  # a person resolves the dispute between the calls
    writes = store.writes
    run_sc(coord, size="large")
    assert len(DisputingReviewer.tasks) == 1
    assert store.dispute == {target: "resolved"}
    assert store.writes == writes


def test_a_failing_review_write_is_recorded_and_the_run_goes_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """W4: 41 spot-checked targets make two review chunks (40 + 1); every review write raises,
    each failure is an error item and both chunks still finish."""
    monkeypatch.setattr(harness, "load_rulepack", _rules({"spot_check.rate": 1}))
    DisputingReviewer.tasks = []
    store = MemoryReviewStore(fail=True)
    coord, _ = coordinator(_producer(41), DisputingReviewer, review_store=lambda _s: store)
    env = run_sc(coord, size="large")
    assert sorted(len(t["target_finding_ids"]) for t in DisputingReviewer.tasks) == [1, 40]
    flags = [f for f in env.findings if f.type == "cross_specialist_inconsistency"]
    assert len(flags) == 2
    failed = [e for e in env.errors if "store write failed" in e.message]
    assert len(failed) == 2
    assert store.writes == 2


@pytest.mark.parametrize("rate", [None, "often", "1.5"])
def test_a_broken_spot_check_rate_skips_tr8(monkeypatch: pytest.MonkeyPatch, rate: Any) -> None:
    monkeypatch.setattr(harness, "load_rulepack", _rules({"spot_check.rate": rate}))
    reviewer = _fresh()
    coord, _ = coordinator(toy("spec_submittal_compliance"), reviewer)
    env = run_sc(coord, size="large")
    assert not env.errors, env.errors
    assert reviewer.tasks == []  # TR-8 was the only trigger
    (check,) = [c for c in env.checks_run if c.check_id == "TR-8"]
    assert (check.result, check.location) == ("skipped", "spot_check.rate")
