"""Pre-qualification PQ-HO-1 reviewer seam tests (DOC3 §P.3.3, §P.14, DOC4 C9)."""

from __future__ import annotations

from amber.core.contract import Confidence, Finding
from amber.core.contract.ids import finding_id, subject_key
from amber.core.contract.tasks.reviewer import ReviewFindingsTask
from amber.specialists.prequal.handoffs import build_review_handoff


def _pq_finding(
    idx: int,
    *,
    ftype: str = "criterion_result",
    kind: str = "extraction",
    with_evidence: bool = True,
) -> Finding:
    subj = {"criteria_set_id": "CS-1", "company_id": f"CMP-{idx}", "criterion_id": f"C-{idx}"}
    eids = [f"EV-PQ-{idx}"] if with_evidence else []
    return Finding(
        finding_id=finding_id(ftype, subj, eids),
        subject_key=subject_key("criterion", subj),
        type=ftype,
        statement="Pre-qualification finding statement.",
        severity="review",
        evidence_ids=eids,
        payload={
            "criteria_set_id": "CS-1",
            "company_id": f"CMP-{idx}",
            "criterion_id": f"C-{idx}",
        },
        confidence=Confidence(
            band="medium",
            kind=kind,  # type: ignore[arg-type]
            calibration="uncalibrated",
            method="pq.rule",
        ),
    )


def test_pq_ho_1_splits_at_40_targets_and_sets_assumption_for_judgment() -> None:
    findings = [_pq_finding(i, kind="judgment") for i in range(45)]
    handoffs = build_review_handoff(findings)
    assert len(handoffs) == 2
    assert [len(h.finding_ids) for h in handoffs] == [40, 5]
    for h in handoffs:
        assert h.target_specialist == "reviewer_challenger"
        assert h.tool == "reviewer.review_findings"
        assert h.mode == "same_run"
        assert h.reason_code == "REVIEW_REQUESTED"
        parsed = ReviewFindingsTask.model_validate(h.task)
        assert parsed.check_kinds == ["assumption", "source_support"]


def test_pq_ho_1_ignores_unverified_findings_and_uses_source_support_for_extraction() -> None:
    unverified = _pq_finding(1, with_evidence=False)
    verified = _pq_finding(2, ftype="possible_alteration", kind="extraction", with_evidence=True)
    handoffs = build_review_handoff([unverified, verified])
    assert len(handoffs) == 1
    parsed = ReviewFindingsTask.model_validate(handoffs[0].task)
    assert parsed.target_finding_ids == [verified.finding_id]
    assert parsed.check_kinds == ["source_support"]
