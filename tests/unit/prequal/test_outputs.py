from datetime import date

from amber.core.contract.tasks.prequal import Milestone
from amber.specialists.prequal.drafts import document_request, lint_neutral
from amber.specialists.prequal.open_items import document_open_item
from amber.specialists.prequal.status import decide_envelope_status


def test_status_precedence() -> None:
    assert decide_envelope_status(error=True, blocked=True) == "error"
    assert decide_envelope_status(blocked=True, blocking_open_item=True) == "blocked"
    assert decide_envelope_status(blocking_open_item=True, limited=True) == "needs_human"
    assert decide_envelope_status(assessable=False, limited=True) == "abstained"
    assert decide_envelope_status(limited=True) == "partial"
    assert decide_envelope_status() == "complete"


def test_neutral_document_request_and_deadline() -> None:
    assert lint_neutral("APPROVED and guaranteed to pass") == ["approved", "guaranteed", "pass"]
    assert lint_neutral(document_request("SYN-1", "current surety letter")) == []
    item = document_open_item(
        open_item_id="SYN-OPEN-1",
        reason_code="DOCUMENT_MISSING",
        company_id="SYN-1",
        document="current surety letter",
        reason="The prior letter is stale.",
        milestones=[Milestone(label="mobilisation", date=date(2026, 12, 5))],
        as_of=date(2026, 12, 1),
        lead_days=3,
        finding_ids=["SYN-FINDING-1"],
        blocking=True,
    )
    assert item.deadline == date(2026, 12, 2)
    assert item.blocking
    assert item.finding_ids == ["SYN-FINDING-1"]


def test_finding_cells_keep_subject_across_outcomes() -> None:
    from amber.core.contract import Confidence
    from amber.specialists.prequal.findings import FindingFactory

    factory = FindingFactory()
    confidence = Confidence(
        band="low", kind="extraction", calibration="uncalibrated", method="test"
    )
    payload = {
        "criteria_set_id": "SYN-CS-1",
        "company_id": "SYN-1",
        "criterion_id": "SYN-C-1",
        "not_assessed_reason": "human_only",
    }
    gap = factory.build(
        "not_assessed",
        payload,
        statement="Human lookup needed.",
        severity="review",
        confidence=confidence,
    )
    assert {value.field: value.value for value in gap.values} == gap.payload
    assessed = {
        "criteria_set_id": payload["criteria_set_id"],
        "company_id": payload["company_id"],
        "criterion_id": payload["criterion_id"],
        "template": "insurance_limit",
        "pqc_id": "PQC-05",
        "criterion_status": "met",
        "operator": ">=",
        "unit": "USD",
        "hard": False,
        "required": True,
    }
    result = FindingFactory().build(
        "criterion_result",
        assessed,
        statement="The stated limit meets the criterion.",
        severity="info",
        confidence=confidence,
    )
    assert result.subject_key == gap.subject_key
    assert result.finding_id != gap.finding_id
    import pytest

    with pytest.raises(ValueError, match="Duplicate"):
        factory.build(
            "not_assessed",
            payload,
            statement="Human lookup needed.",
            severity="review",
            confidence=confidence,
        )
