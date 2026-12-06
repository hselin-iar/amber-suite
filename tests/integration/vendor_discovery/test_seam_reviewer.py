"""Vendor discovery REVIEW_REQUESTED (VD-HO-3) reviewer seam tests (DOC4 C9)."""

from __future__ import annotations

from amber.core.contract import Confidence, Finding
from amber.core.contract.ids import finding_id, subject_key
from amber.core.contract.tasks.reviewer import ReviewFindingsTask
from amber.specialists.vendor_discovery.handoffs import build_review_handoff


def _vd_finding(
    idx: int,
    *,
    ftype: str = "vendor_discovery.vendor_candidate",
    kind: str = "judgment",
) -> Finding:
    subj = {"company_id": f"CMP-{idx:03d}"}
    eids = [f"EV-VD-{idx}"]
    return Finding(
        finding_id=finding_id(ftype, subj, eids),
        subject_key=subject_key("company", subj),
        type=ftype,
        statement="Candidate role verified from source.",
        severity="info",
        evidence_ids=eids,
        payload={"company_id": f"CMP-{idx:03d}", "legal_name": f"Vendor {idx} LLC"},
        confidence=Confidence(
            band="medium",
            kind=kind,  # type: ignore[arg-type]
            calibration="uncalibrated",
            method="vd.fit",
        ),
    )


def test_vd_review_handoff_targets_only_judgment_candidates_in_batches_of_40() -> None:
    findings = [_vd_finding(i, kind="judgment") for i in range(43)]
    findings.append(_vd_finding(99, kind="extraction"))
    findings.append(
        _vd_finding(100, ftype="vendor_discovery.vendor_lead_unranked", kind="judgment")
    )

    handoffs = build_review_handoff(findings)
    assert len(handoffs) == 2
    assert [len(h.finding_ids) for h in handoffs] == [40, 3]
    for h in handoffs:
        assert h.target_specialist == "reviewer_challenger"
        assert h.tool == "reviewer.review_findings"
        assert h.mode == "same_run"
        assert h.reason_code == "REVIEW_REQUESTED"
        parsed = ReviewFindingsTask.model_validate(h.task)
        assert parsed.check_kinds == ["source_support"]
