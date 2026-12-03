"""The reviewer trigger inside the coordinator (DOC3-RC §P.3.6; A10 row 12): after the
producers finish, a Large run asks the reviewer about its triggered targets (here the TR-8 spot
check of the toy's verified-band finding); Small runs never do; `reviewer.enabled=false` sends
the targets to a person instead (A2); a re-call never runs the review twice."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from decimal import Decimal
from typing import Any, ClassVar

from amber.core.contract.base import SpecialistId, StrictModel
from amber.core.contract.envelope import Envelope
from amber.core.contract.tasks.reviewer import ReviewFindingsTask
from amber.core.coordinator import Coordinator
from amber.core.specialist import CorePlan, Phase, RunContext, ToolEntry
from tests.integration.coordinator.harness import (
    OPERATOR,
    ToyWiring,
    coordinator,
    profile,
    request,
    tool_of,
    toy,
)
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


def _run(coord: Coordinator, *, size: Any) -> Envelope:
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
    env = _run(coord, size="large")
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
    _run(coord, size="small")
    assert reviewer.tasks == []


def test_a_recall_replays_the_review_node() -> None:
    reviewer = _fresh()
    coord, _ = coordinator(toy("spec_submittal_compliance"), reviewer)
    _run(coord, size="large")
    _run(coord, size="large")
    assert len(reviewer.tasks) == 1  # same request id: the completed node is replayed (F3)


def test_reviewer_disabled_sends_targets_to_a_person() -> None:
    """A2: `reviewer.enabled=false` -> triggered targets become open items, no review run."""
    reviewer = _fresh()
    wiring = ToyWiring()
    wiring.profiles["cloud"] = profile().model_copy(update={"flags": {"reviewer.enabled": False}})
    coord, _ = coordinator(toy("spec_submittal_compliance"), reviewer, wiring=wiring)
    env = _run(coord, size="large")
    assert reviewer.tasks == []
    items = [o for o in env.open_items if o.reason_code == "REVIEW_CHALLENGE"]
    assert len(items) == 1
    assert items[0].finding_ids == [f.finding_id for f in env.findings]
