"""Inbound seams (L-12; DOC3-reviewer_challenger §P.2.6, §P.11): the reviewer's golden payloads
for the seven senders validate against its task models, still validate once the coordinator
completes them, and refuse unknown fields. Where a sender's own model or builder exists on this
base, its output is checked against the receiver too, so a sender change breaks this test."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from amber.core.contract.finding import Confidence, Finding
from amber.core.contract.tasks.reviewer import ChallengePairwiseTask, ReviewFindingsTask

ROOT = Path(__file__).resolve().parents[3]
GOLDEN = ROOT / "fixtures" / "reviewer" / "seams"
SHARED_SEAMS = ROOT / "fixtures" / "seams"

SENDERS: dict[str, type[BaseModel]] = {
    "PQ-HO-1": ReviewFindingsTask,
    "SC-REVIEW_REQUESTED": ReviewFindingsTask,
    "LT-REVIEW_REQUESTED": ReviewFindingsTask,
    "BL-REVIEW_REQUESTED": ReviewFindingsTask,
    "BL-REVIEW_REQUESTED-pairwise": ChallengePairwiseTask,
    "SR-REVIEW_REQUESTED": ReviewFindingsTask,
    "PD-HO-5": ReviewFindingsTask,
    "VD-HO-3": ReviewFindingsTask,
}
REVIEW_SENDERS = [name for name, model in SENDERS.items() if model is ReviewFindingsTask]
COMPLETION: dict[str, Any] = {
    "producer_model_family": "provider-A-family",
    "producer_model_id": "provider-A/model-x-pinned",
    "rubric_version": "rc-rubric-0.3",
    "round_no": 1,
}


def _load(name: str) -> dict[str, Any]:
    return json.loads((GOLDEN / f"{name}.json").read_text())


def _load_shared(name: str) -> dict[str, Any]:
    """A sender's seam file is a bare task or a handoff wrapper that holds it under `task`."""
    data = json.loads((SHARED_SEAMS / f"{name}.json").read_text())
    return data.get("task", data)


def test_golden_set_is_exactly_the_seven_senders() -> None:
    on_disk = {p.stem for p in GOLDEN.glob("*.json") if not p.stem.endswith(".completed")}
    assert on_disk == set(SENDERS)


@pytest.mark.parametrize("name", sorted(SENDERS))
def test_golden_as_sent_validates_and_roundtrips(name: str) -> None:
    sent = _load(name)
    task = SENDERS[name].model_validate(sent)
    assert task.model_dump(mode="json", exclude_unset=True) == sent


@pytest.mark.parametrize("name", REVIEW_SENDERS)
def test_golden_still_validates_after_completion(name: str) -> None:
    sent = _load(name)
    codes = sorted({*sent.get("trigger_codes", []), "TR-1"})
    completed = ReviewFindingsTask.model_validate({**sent, **COMPLETION, "trigger_codes": codes})
    assert completed.target_finding_ids == sent["target_finding_ids"]
    assert completed.check_kinds == sent.get("check_kinds")
    assert completed.trigger_codes == codes


def test_pairwise_golden_completion_and_defaults() -> None:
    sent = _load("BL-REVIEW_REQUESTED-pairwise")
    task = ChallengePairwiseTask.model_validate(sent)
    assert (task.trials_per_order, task.trigger_codes) == (1, ["TR-4"])
    completed = ChallengePairwiseTask.model_validate(
        {**sent, "rubric_version": "rc-rubric-0.3", "round_no": 1}
    )
    assert completed.rubric_version == "rc-rubric-0.3"


def test_completed_golden_validates() -> None:
    data = json.loads((GOLDEN / "LT-REVIEW_REQUESTED.completed.json").read_text())
    task = ReviewFindingsTask.model_validate(data)
    assert task.model_dump(mode="json", exclude_unset=True) == data
    assert {k: v for k, v in data.items() if k in _load("LT-REVIEW_REQUESTED")} == _load(
        "LT-REVIEW_REQUESTED"
    )


@pytest.mark.parametrize("extra", ["price_view", "replacement_value", "verdict", "unknown"])
@pytest.mark.parametrize("name", sorted(SENDERS))
def test_golden_with_unknown_field_is_refused(name: str, extra: str) -> None:
    with pytest.raises(ValidationError) as err:
        SENDERS[name].model_validate({**_load(name), extra: True})
    assert [e["type"] for e in err.value.errors()] == ["extra_forbidden"]


def test_shared_seam_fixtures_validate_when_present() -> None:
    present = [n for n in SENDERS if (SHARED_SEAMS / f"{n}.json").exists()]
    if not present:
        pytest.skip(f"no sender-owned reviewer seam files under {SHARED_SEAMS} on this base")
    for name in present:
        SENDERS[name].model_validate(_load_shared(name))


# ---- sender-side models and builders that exist on this base --------------------------------


def test_product_discovery_pd_ho_5_model_output_validates() -> None:
    from amber.core.contract.tasks.product_discovery import PdHo5Task

    sent = PdHo5Task.model_validate(_load("PD-HO-5")).model_dump(mode="json")
    assert ReviewFindingsTask.model_validate(sent).check_kinds == ["source_support"]
    default = PdHo5Task.model_validate({"target_finding_ids": ["F-SYNPD0000000000000000001N"]})
    ReviewFindingsTask.model_validate(default.model_dump(mode="json"))


def test_compliance_review_request_builder_output_validates() -> None:
    from amber.specialists.compliance.rules.handoffs import build_review_request

    ids = _load("SC-REVIEW_REQUESTED")["target_finding_ids"]
    handoff = build_review_request(ids)
    assert (handoff.target_specialist, handoff.tool) == (
        "reviewer_challenger",
        "reviewer.review_findings",
    )
    task = ReviewFindingsTask.model_validate(handoff.task)
    assert (task.check_kinds, task.trigger_codes) == (None, ["TR-6"])


def test_vendor_discovery_review_builder_output_validates() -> None:
    from amber.specialists.vendor_discovery.handoffs import build_review_handoff

    ids = _load("VD-HO-3")["target_finding_ids"]
    findings = [
        Finding(
            finding_id=fid,
            subject_key=f"SK-SYNVD{i:021d}",
            type="vendor_discovery.vendor_candidate",
            statement="Synthetic candidate.",
            severity="review",
            confidence=Confidence(
                band="medium", kind="judgment", calibration="uncalibrated", method="synthetic"
            ),
            evidence_ids=[],
        )
        for i, fid in enumerate(ids)
    ]
    (handoff,) = build_review_handoff(findings)
    assert handoff.tool == "reviewer.review_findings"
    assert handoff.task == _load("VD-HO-3")
    ReviewFindingsTask.model_validate(handoff.task)


def test_schedule_risk_sender_source() -> None:
    pytest.importorskip(
        "amber.core.contract.tasks.schedule_risk",
        reason="B5 unbuilt: no schedule_risk tasks module or sender fixture to cross-check; "
        "the DOC3 §P.2.6 golden SR-REVIEW_REQUESTED.json is validated above",
    )
    path = SHARED_SEAMS / "SR-REVIEW_REQUESTED.json"
    if not path.exists():
        pytest.skip(f"schedule_risk has a tasks module but no sender seam file at {path}")
    ReviewFindingsTask.model_validate(_load_shared("SR-REVIEW_REQUESTED"))
