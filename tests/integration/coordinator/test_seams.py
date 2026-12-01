"""`make test-seams`: every `fixtures/seams/*.json` through the coordinator's handoff routing
against the receiver's real model (DOC4.md CHECKPOINT 3, SP9).

A seam fixture is a `HandoffRequest` (target_specialist, tool, task, reason_code, finding_ids,
mode), optionally wrapped as `{"sender": "<specialist_id>", "handoff": {...}}`. The file name is the
DOC3 handoff id. A fixture passes when `handoffs.route` schedules it (a same-run node or a
follow-up child run): the target and tool are known and the completed task validates against the
receiver's model. Receivers come from the registry, or the fakes over the published task models
(`tests/fakes/receivers.py`) until the receiving specialist registers.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import pytest

from amber.core.contract.base import SpecialistId
from amber.core.contract.envelope import HandoffRequest
from amber.core.coordinator.handoffs import (
    AsOpenItem,
    Dropped,
    FollowUp,
    HandoffLedger,
    SameRun,
    Source,
    route,
)
from tests.fakes.receivers import receiver_registry
from tests.integration.coordinator.harness import Completion

SEAMS = Path(__file__).resolve().parents[3] / "fixtures" / "seams"
SENDER_BY_PREFIX = {
    "BL": "bid_leveling",
    "SC": "spec_submittal_compliance",
    "SR": "schedule_delivery_risk",
    "LT": "lead_time_prediction",
    "PQ": "vendor_prequalification",
    "PD": "product_discovery",
    "VD": "vendor_discovery",
}


def run_seam(path: Path) -> SameRun | FollowUp | AsOpenItem | Dropped:
    raw: dict[str, Any] = json.loads(path.read_text())
    body = raw.get("handoff", raw)
    sender = cast(
        SpecialistId,
        raw.get("sender") or SENDER_BY_PREFIX.get(path.stem.split("-", 1)[0], "bid_leveling"),
    )
    handoff = HandoffRequest.model_validate(body)
    return route(
        handoff,
        source=Source("RUN-SEAM", "N-SEAM", sender, 0, "R-SEAM"),
        registry=receiver_registry(),
        ledger=HandoffLedger(),
        # criteria_set_hash is coordinator-completed: a fixed synthetic frozen set
        sources=Completion({k: "sha256:" + "0" * 64 for k in ("CS-1", "CS-SEAM")}),
    )


FIXTURES = sorted(SEAMS.glob("*.json")) if SEAMS.exists() else []


@pytest.mark.parametrize("path", FIXTURES, ids=lambda p: p.stem)
def test_seam_fixture_routes_against_the_receiver(path: Path) -> None:
    decision = run_seam(path)
    if isinstance(decision, AsOpenItem):
        pytest.fail(f"{path.stem}: {decision.open_item.needed}")
    assert isinstance(decision, SameRun | FollowUp), decision


def test_the_runner_refuses_a_fixture_the_receiver_rejects(tmp_path: Path) -> None:
    bad = tmp_path / "PD-HO-9.json"
    bad.write_text(
        json.dumps(
            {
                "target_specialist": "vendor_discovery",
                "tool": "vendor_discovery.find_vendors",
                "task": {"not_a_field": 1},
                "reason_code": "PD-HO-9",
                "finding_ids": [],
                "mode": "same_run",
            }
        )
    )
    decision = run_seam(bad)
    assert isinstance(decision, AsOpenItem)
    assert "does not validate" in decision.open_item.needed


def test_receivers_cover_the_published_task_models() -> None:
    registry = receiver_registry()
    assert "prequal.assess_vendors" in registry["vendor_prequalification"].tools
    assert "product_discovery.find_alternatives" in registry["product_discovery"].tools
