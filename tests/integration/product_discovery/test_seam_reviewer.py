"""Product discovery PD-HO-5 reviewer seam tests (DOC3 §P.3.9, §P.14, DOC4 C9)."""

from __future__ import annotations

from decimal import Decimal

from amber.core.agent import CoreOutcome
from amber.core.contract import Confidence, Evidence, EvidenceSide, EvidenceTier, Finding, Locator
from amber.core.contract.ids import finding_id, subject_key
from amber.core.contract.tasks.reviewer import ReviewFindingsTask
from amber.specialists.product_discovery.handoffs import build_pd_ho_5
from amber.specialists.product_discovery.specialist import ProductDiscoverySpecialist
from tests.integration.toy.toy import DOC_A, make_context


def _ev(suffix: str) -> Evidence:
    return Evidence(
        evidence_id=f"EV-PD-{suffix}",
        tier=EvidenceTier.DOCUMENT_TEXT,
        side=EvidenceSide.CLAIM,
        document_id=DOC_A,
        document_version_hash="sha256:pd-doc",
        locator=Locator(page=1, bbox=None, char_span=(0, 20)),
        content_hash=f"sha256:pd-{suffix}",
        quote="Synthetic product specification statement.",
        verified=True,
    )


def _completeness(product_id: str, pct: str, unknown_count: int, ev: Evidence) -> Finding:
    payload = {
        "product_id": product_id,
        "requirement_set_id": "RS-1",
        "required_total": 4,
        "required_evidenced": 3,
        "completeness_pct": pct,
        "unknown_count": unknown_count,
        "conflict_count": 0,
        "sort_key": f"{pct}|{unknown_count}|0",
        "rank_position": 1,
        "listed_as": "alternative",
    }
    subj = {"product_id": product_id, "requirement_set_id": "RS-1"}
    return Finding(
        finding_id=finding_id("product_discovery.candidate_completeness", subj, [ev.evidence_id]),
        subject_key=subject_key("candidate_completeness", subj),
        type="product_discovery.candidate_completeness",
        statement="3 of 4 required parameters evidenced.",
        severity="info",
        evidence_ids=[ev.evidence_id],
        payload=payload,
        confidence=Confidence(
            band="medium", kind="extraction", calibration="uncalibrated", method="pd.completeness"
        ),
    )


def _stale_maker(product_id: str, ev: Evidence, *, kind: str = "judgment") -> Finding:
    subj = {"product_id": product_id, "document_id": DOC_A}
    return Finding(
        finding_id=finding_id("product_discovery.stale_maker_document", subj, [ev.evidence_id]),
        subject_key=subject_key("product_document", subj),
        type="product_discovery.stale_maker_document",
        statement="Datasheet is superseded by a newer revision statement.",
        severity="review",
        evidence_ids=[ev.evidence_id],
        payload={
            "product_id": product_id,
            "document_id": DOC_A,
            "superseded_by": "REV-2026-11",
        },
        confidence=Confidence(
            band="medium",
            kind=kind,  # type: ignore[arg-type]
            calibration="uncalibrated",
            method="pd.supersession",
        ),
    )


def test_pd_ho_5_only_fires_for_judgment_supersession_or_tied_completeness() -> None:
    ev1, ev2 = _ev("1"), _ev("2")
    c1 = _completeness("PRD-1", "75.0", 1, ev1)
    c2 = _completeness("PRD-2", "50.0", 2, ev2)
    non_judg_stale = _stale_maker("PRD-1", ev1, kind="extraction")
    assert build_pd_ho_5([c1, c2, non_judg_stale]) is None

    c2_tie = _completeness("PRD-2", "75.0", 1, ev2)
    tie_req = build_pd_ho_5([c1, c2_tie])
    assert tie_req is not None
    assert tie_req.target_specialist == "reviewer_challenger"
    assert tie_req.tool == "reviewer.review_findings"
    assert tie_req.mode == "same_run"
    assert tie_req.reason_code == "REVIEW_REQUESTED"
    parsed_tie = ReviewFindingsTask.model_validate(tie_req.task)
    assert parsed_tie.target_finding_ids == [c1.finding_id, c2_tie.finding_id]
    assert parsed_tie.check_kinds == ["source_support"]

    judg_stale = _stale_maker("PRD-1", ev1, kind="judgment")
    stale_req = build_pd_ho_5([c1, judg_stale])
    assert stale_req is not None
    parsed_stale = ReviewFindingsTask.model_validate(stale_req.task)
    assert parsed_stale.target_finding_ids == [judg_stale.finding_id]


def test_pd_ho_5_emitted_from_specialist_assemble() -> None:
    ev1, ev2 = _ev("1"), _ev("2")
    judg_stale = _stale_maker("PRD-1", ev1, kind="judgment")
    task_dict = {
        "item_id": "ITM-1",
        "equipment_class": "ats",
        "spec_ref": {"document_id": DOC_A, "section": "26 36 00"},
        "reason": "LATE",
    }
    ctx = make_context(task_dict).ctx
    from amber.core.contract.tasks.product_discovery import FindAlternativesTask

    outcome = CoreOutcome(
        mode="pipeline",
        findings=[judg_stale, _completeness("PRD-1", "75.0", 1, ev2)],
        evidence={ev1.evidence_id: ev1, ev2.evidence_id: ev2},
        data=FindAlternativesTask.model_validate(task_dict),
    )
    env = ProductDiscoverySpecialist().assemble("product_discovery.find_alternatives", outcome, ctx)
    review_reqs = [h for h in env.handoff_requests if h.reason_code == "REVIEW_REQUESTED"]
    assert len(review_reqs) == 1
    assert ReviewFindingsTask.model_validate(review_reqs[0].task).target_finding_ids == [
        judg_stale.finding_id
    ]
    assert Decimal("1") == Decimal(1)
