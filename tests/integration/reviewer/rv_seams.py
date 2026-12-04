"""Seam runner for DOC3-RC §P.13 row 13: a sender's fixture (`fixtures/reviewer/seams/`) is
sent as the sender node's `REVIEW_REQUESTED` handoff through the real coordinator, and the
reviewer (a recording fake over the real task models) receives the completed task."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any, ClassVar, cast

from amber.core.contract.base import SpecialistId
from amber.core.contract.envelope import Envelope, HandoffRequest
from amber.core.contract.tasks.reviewer import (
    ChallengePairwiseTask,
    CheckConsistencyTask,
    ReviewFindingsTask,
)
from amber.core.specialist import ToolEntry
from tests.integration.coordinator.harness import OPERATOR, coordinator, request, tool_of, toy
from tests.integration.reviewer.test_rv_trigger_coordinator import FakeReviewer

SEAMS = Path(__file__).resolve().parents[3] / "fixtures" / "reviewer" / "seams"
SENDERS: Mapping[str, SpecialistId] = {
    "BL": "bid_leveling",
    "SC": "spec_submittal_compliance",
    "SR": "schedule_delivery_risk",
    "LT": "lead_time_prediction",
    "PQ": "vendor_prequalification",
    "PD": "product_discovery",
    "VD": "vendor_discovery",
}


class SeamReviewer(FakeReviewer):
    """Records every completed task, for all three reviewer tools."""

    tools: ClassVar[Mapping[str, ToolEntry]] = {
        "reviewer.review_findings": ToolEntry(
            ReviewFindingsTask, ("no_challenge_raised",), "medium", "Review findings (fake)."
        ),
        "reviewer.challenge_pairwise": ToolEntry(
            ChallengePairwiseTask, ("no_challenge_raised",), "small", "Pairwise (fake)."
        ),
        "reviewer.check_consistency": ToolEntry(
            CheckConsistencyTask, ("no_challenge_raised",), "small", "Consistency (fake)."
        ),
    }


def route_sender(name: str) -> tuple[dict[str, Any], Envelope]:
    """Send fixture `name` from its sender; return the reviewer's completed task and package."""
    sent: dict[str, Any] = json.loads((SEAMS / f"{name}.json").read_text())
    tool = (
        "reviewer.challenge_pairwise" if name.endswith("pairwise") else "reviewer.review_findings"
    )
    sender = SENDERS[name.split("-", 1)[0]]
    ids = sent.get("target_finding_ids") or [
        sent["comparison_finding_id"],
        sent["left_ref"]["finding_id"],
        sent["right_ref"]["finding_id"],
    ]
    handoff = HandoffRequest(
        target_specialist="reviewer_challenger",
        tool=tool,
        task=sent,
        reason_code="REVIEW_REQUESTED",
        finding_ids=cast(list[str], ids),
        mode="same_run",
    )
    SeamReviewer.tasks = []
    coord, _ = coordinator(toy(sender, handoffs=[handoff]), SeamReviewer)
    env = asyncio.run(
        coord.run(
            request(size_hint="medium"), access=OPERATOR, specialist=sender, tool=tool_of(sender)
        )
    )
    (task,) = SeamReviewer.tasks
    return task, env


def check_review_seam(name: str) -> None:
    sent: dict[str, Any] = json.loads((SEAMS / f"{name}.json").read_text())
    task, env = route_sender(name)
    assert env.status != "error", env.errors
    for key, value in sent.items():
        assert task[key] == value, key  # the sender's values reach the reviewer unchanged
    assert task["round_no"] == 1
    ReviewFindingsTask.model_validate(task)
