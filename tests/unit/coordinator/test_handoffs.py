"""Handoff routing and coordinator-completed fields (DOC3-overall §3.8; R10; BL CR-02)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import Field

from amber.core.contract.base import SpecialistId, StrictModel
from amber.core.contract.registries import OpenItemReason
from amber.core.coordinator.handoffs import (
    LEAF_SPECIALISTS,
    AsOpenItem,
    Dropped,
    FollowUp,
    HandoffLedger,
    LedgerEntry,
    NoCompletionSources,
    SameRun,
    Source,
    complete_task,
    route,
)
from amber.core.specialist import BaseSpecialist
from tests.integration.coordinator.harness import Completion, handoff, toy


def source(specialist: SpecialistId = "bid_leveling", depth: int = 0) -> Source:
    return Source("RUN-1", "N-1", specialist, depth, "R-1")


REGISTRY: Mapping[str, type[BaseSpecialist]] = {
    t.id: t for t in (toy("bid_leveling"), toy("lead_time_prediction"), toy("product_discovery"))
}


def decide(h: Any, src: Source | None = None, ledger: HandoffLedger | None = None) -> Any:
    return route(
        h,
        source=src or source(),
        registry=REGISTRY,
        ledger=ledger or HandoffLedger(),
        sources=NoCompletionSources(),
    )


def test_leaf_constant() -> None:
    assert frozenset({"reviewer_challenger"}) == LEAF_SPECIALISTS


def test_a_leaf_handoff_is_dropped() -> None:
    d = decide(handoff("lead_time_prediction"), source("reviewer_challenger"))
    assert isinstance(d, Dropped)


def test_same_run_becomes_a_node() -> None:
    d = decide(handoff("lead_time_prediction"))
    assert isinstance(d, SameRun)
    assert (d.node.specialist, d.node.tool) == ("lead_time_prediction", "lead_time.read_value")


def test_follow_up_at_depth_zero_is_a_child_run() -> None:
    d = decide(handoff("product_discovery", mode="follow_up"))
    assert isinstance(d, FollowUp)
    assert d.target == "product_discovery"


def test_follow_up_from_inside_a_follow_up_is_an_open_item() -> None:
    d = decide(handoff("lead_time_prediction", mode="follow_up"), source("product_discovery", 1))
    assert isinstance(d, AsOpenItem)
    assert d.open_item.reason_code == OpenItemReason.EVIDENCE_INSUFFICIENT
    assert "depth 2" in d.open_item.needed
    assert d.open_item.from_role == "product_discovery"


def test_same_run_inside_a_follow_up_is_allowed() -> None:
    d = decide(handoff("lead_time_prediction"), source("product_discovery", 1))
    assert isinstance(d, SameRun)


def test_unregistered_target_is_an_open_item() -> None:
    d = decide(handoff("schedule_delivery_risk"))
    assert isinstance(d, AsOpenItem)
    assert "not registered" in d.open_item.needed


def test_a_task_the_receiver_refuses_is_an_open_item() -> None:
    h = handoff("lead_time_prediction").model_copy(update={"task": {"label": 1, "extra": True}})
    d = decide(h)
    assert isinstance(d, AsOpenItem)
    assert "does not validate" in d.open_item.needed


# --- completion -------------------------------------------------------------------------------


class AssessTask(StrictModel):
    criteria_set_id: str
    criteria_set_hash: str


class UpstreamRef(StrictModel):
    reason_code: str
    result_id: str
    bidder_id: str | None = None
    caller_finding_ids: list[str] = Field(default_factory=list[str])


class LevelTask(StrictModel):
    label: str
    upstream_results: list[UpstreamRef] = Field(default_factory=list[UpstreamRef])


def test_criteria_set_hash_is_completed() -> None:
    out = complete_task(
        {"criteria_set_id": "CS-1"},
        AssessTask,
        target="vendor_prequalification",
        ledger=HandoffLedger(),
        sources=Completion({"CS-1": "a" * 64}),
    )
    assert out == {"criteria_set_id": "CS-1", "criteria_set_hash": "a" * 64}
    AssessTask.model_validate(out)


def test_upstream_results_come_from_the_handoff_ledger() -> None:
    ledger = HandoffLedger()
    done = LedgerEntry(
        "H-1",
        "bid_leveling",
        "N-1",
        "BL-HO-2",
        "lead_time_prediction",
        "lead_time.read_value",
        "same_run",
        ["F-1"],
        state="done",
        result_id="R-LT",
    )
    other = LedgerEntry(
        "H-2",
        "spec_submittal_compliance",
        "N-2",
        "SC-HO-1",
        "schedule_delivery_risk",
        "schedule_risk.x",
        "same_run",
        [],
        state="done",
        result_id="R-SR",
    )
    pending = LedgerEntry(
        "H-3",
        "bid_leveling",
        "N-1",
        "BL-HO-3",
        "schedule_delivery_risk",
        "schedule_risk.x",
        "same_run",
        [],
    )
    for e in (done, other, pending):
        ledger.record(e)
    sent = {"label": "x", "upstream_results": [{"reason_code": "BL-HO-9", "result_id": "R-AMBER"}]}
    out = complete_task(
        sent, LevelTask, target="bid_leveling", ledger=ledger, sources=NoCompletionSources()
    )
    assert out["upstream_results"] == [
        {"reason_code": "BL-HO-9", "result_id": "R-AMBER"},
        {"reason_code": "BL-HO-2", "result_id": "R-LT", "caller_finding_ids": ["F-1"]},
    ]
    LevelTask.model_validate(out)


def test_fields_the_receiver_does_not_declare_are_not_added() -> None:
    out = complete_task(
        {"label": "x", "criteria_set_id": "CS-1"},
        PlainTask,
        target="bid_leveling",
        ledger=HandoffLedger(),
        sources=Completion({"CS-1": "a" * 64}),
    )
    assert out == {"label": "x", "criteria_set_id": "CS-1"}


class PlainTask(StrictModel):
    label: str
    criteria_set_id: str
