"""Lead-time outbound seams (LT-HO-1..3, REVIEW_REQUESTED) and coordinator routing (DOC4 C9)."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

from amber.core.agent.pipeline import CoreOutcome
from amber.core.contract import Confidence, Evidence, EvidenceSide, EvidenceTier, Finding, Locator
from amber.core.contract.finding import Interval
from amber.core.contract.ids import finding_id, subject_key
from amber.core.contract.tasks.lead_time import EstimateLeadTimeTask
from amber.core.contract.tasks.product_discovery import ResolveProductTask
from amber.core.contract.tasks.reviewer import ReviewFindingsTask
from amber.core.contract.tasks.vendor_discovery import FindVendorsTask
from amber.specialists.lead_time.handoffs import (
    build_lt_ho_1,
    build_lt_ho_2,
    build_lt_ho_3,
    build_review_request,
    plan_handoffs,
)
from tests.integration.toy.toy import DOC_A, make_context

_REG = {"country": "US", "postal_code": "20101"}


def _estimate_finding(
    item_id: str = "ITM-GEN", *, fid_suffix: str = "1"
) -> tuple[Finding, Evidence]:
    ev = Evidence(
        evidence_id=f"EV-LT-{fid_suffix}",
        tier=EvidenceTier.DOCUMENT_TEXT,
        side=EvidenceSide.CLAIM,
        document_id=DOC_A,
        document_version_hash="sha256:lt-doc",
        locator=Locator(page=1, bbox=None, char_span=(0, 24)),
        content_hash="sha256:lt-quote",
        quote="Lead time 14 weeks ARO",
        verified=True,
    )
    payload = {
        "item_id": item_id,
        "p10_days": 84,
        "p50_days": 98,
        "p80_days": 112,
        "milestone_pair": {
            "start_event": "PO_PLACED",
            "end_event": "DELIVERED_TO_SITE",
            "calendar": "CALENDAR_DAYS",
        },
        "stages": [{"stage": "FABRICATION", "duration_days": "98", "calendar": "CALENDAR_DAYS"}],
        "method": "quote_override_class_spread",
        "as_of": "2026-11-20",
        "valid_until": "2027-02-20",
        "commitment_status": "prediction_not_commitment",
        "evidence_confidence": {"band": "medium"},
    }
    subj = {"item_id": item_id}
    fid = finding_id("lead_time.lead_time_estimate", subj, [ev.evidence_id])
    finding = Finding(
        finding_id=fid,
        subject_key=subject_key("item", subj),
        type="lead_time.lead_time_estimate",
        statement="Estimated lead time is P50 98 days, P80 112 days.",
        severity="info",
        evidence_ids=[ev.evidence_id],
        payload=payload,
        confidence=Confidence(
            band="medium",
            kind="judgment",
            calibration="uncalibrated",
            method="quote_override_class_spread",
            interval=Interval(
                p10=Decimal("84"),
                p50=Decimal("98"),
                p80=Decimal("112"),
                unit="days",
                level=Decimal("0.70"),
                method="quote_override_class_spread",
                calibrated=False,
            ),
        ),
    )
    return finding, ev


def test_lt_ho_1_builds_and_suppresses_in_schedule_risk_followup() -> None:
    task = {
        "items": [
            {
                "item_id": "ITM-GEN",
                "equipment_class": "generator_diesel",
                "quantity": 1,
                "spec_section": "263213",
            }
        ],
        "ship_to_region": _REG,
        "accept_default_milestones": True,
    }
    est, _ = _estimate_finding("ITM-GEN")
    ctx_root = make_context(task).ctx
    ho1 = build_lt_ho_1(ctx_root, "RES-LT-1", [est])
    assert ho1 is not None
    assert ho1.target_specialist == "schedule_delivery_risk"
    assert ho1.tool == "schedule_risk.assess_delivery_risk"
    assert ho1.mode == "same_run"
    assert ho1.reason_code == "LT-HO-1"
    assert ho1.task == {"items": [{"item_id": "ITM-GEN", "lead_time_result_id": "RES-LT-1"}]}

    # D-7: suppressed inside a schedule_delivery_risk follow-up child run
    req_fu = ctx_root.request.model_copy(
        update={
            "caller": "specialist:schedule_delivery_risk",
            "correlation_id": "CORR-follow_up-1",
        }
    )
    ctx_fu = make_context(task).ctx
    ctx_fu_parent = replace(
        ctx_fu, request=req_fu, follow_up_parent="schedule_delivery_risk", depth=1
    )
    assert build_lt_ho_1(ctx_fu_parent, "RES-LT-1", [est]) is None


def test_lt_ho_2_validates_against_find_vendors_task() -> None:
    est_task = EstimateLeadTimeTask.model_validate(
        {
            "items": [
                {
                    "item_id": "ITM-GEN",
                    "equipment_class": "generator_diesel",
                    "rating": {"value": "2000", "unit": "kW"},
                    "quantity": 1,
                    "spec_section": "263213",
                }
            ],
            "ship_to_region": _REG,
            "accept_default_milestones": True,
        }
    )
    est, _ = _estimate_finding("ITM-GEN")
    ho2 = build_lt_ho_2(est_task, "RES-LT-2", [est])
    assert ho2 is not None
    assert ho2.target_specialist == "vendor_discovery"
    assert ho2.tool == "vendor_discovery.find_vendors"
    assert ho2.mode == "same_run"
    assert ho2.reason_code == "LT-HO-2"
    parsed = FindVendorsTask.model_validate(ho2.task)
    assert parsed.need.kind == "PRODUCT_CLASS"
    assert parsed.need.spec_section == "26 32 13"
    assert parsed.need.requirement_set_id is None
    assert parsed.context.upstream_result_ids == ["RES-LT-2"]
    assert parsed.context.requested_by is None
    assert "criteria_set_id" not in ho2.task


def test_lt_ho_3_validates_against_resolve_product_task() -> None:
    est_task = EstimateLeadTimeTask.model_validate(
        {
            "items": [
                {
                    "item_id": "ITM-GEN",
                    "equipment_class": "generator_diesel",
                    "rating": {"value": "2000", "unit": "kW"},
                    "quantity": 1,
                    "spec_section": "26 32 13",
                }
            ],
            "ship_to_region": _REG,
            "accept_default_milestones": True,
        }
    )
    est, ev = _estimate_finding("ITM-GEN")
    ho3 = build_lt_ho_3(est_task, [est], {ev.evidence_id: ev})
    assert ho3 is not None
    assert ho3.target_specialist == "product_discovery"
    assert ho3.tool == "product_discovery.resolve_product"
    assert ho3.mode == "same_run"
    assert ho3.reason_code == "LT-HO-3"
    parsed = ResolveProductTask.model_validate(ho3.task)
    assert parsed.mentions[0].mention_id == "ITM-GEN"
    assert parsed.rating is not None
    assert parsed.rating.unit_ucum == "kW"


def test_lt_review_requested_validates_against_review_findings_task() -> None:
    est, ev = _estimate_finding("ITM-GEN")
    opt = Finding(
        finding_id=finding_id(
            "lead_time.quote_optimistic", {"item_id": "ITM-GEN"}, [ev.evidence_id]
        ),
        subject_key=subject_key("item", {"item_id": "ITM-GEN"}),
        type="lead_time.quote_optimistic",
        statement="Quoted lead time sits below the verified range.",
        severity="review",
        evidence_ids=[ev.evidence_id],
        payload={"item_id": "ITM-GEN", "quote_id": "Q-1", "p10_days": 84},
        confidence=Confidence(
            band="medium", kind="judgment", calibration="uncalibrated", method="quote_spread_check"
        ),
    )
    conf = Finding(
        finding_id=finding_id(
            "lead_time.evidence_conflict", {"item_id": "ITM-GEN"}, [ev.evidence_id]
        ),
        subject_key=subject_key("item", {"item_id": "ITM-GEN"}),
        type="lead_time.evidence_conflict",
        statement="Sources report differing durations.",
        severity="review",
        evidence_ids=[ev.evidence_id],
        payload={"item_id": "ITM-GEN"},
        confidence=Confidence(
            band="medium", kind="judgment", calibration="uncalibrated", method="evidence_compare"
        ),
    )
    req = build_review_request([est, opt, conf])
    assert req is not None
    assert req.target_specialist == "reviewer_challenger"
    assert req.tool == "reviewer.review_findings"
    assert req.mode == "same_run"
    assert req.reason_code == "REVIEW_REQUESTED"
    parsed = ReviewFindingsTask.model_validate(req.task)
    assert parsed.target_finding_ids == [opt.finding_id, conf.finding_id]
    assert set(parsed.check_kinds or ()) == {"assumption", "source_support"}


def test_plan_handoffs_emits_expected_routes() -> None:
    est_task = EstimateLeadTimeTask.model_validate(
        {
            "items": [
                {
                    "item_id": "ITM-GEN",
                    "equipment_class": "generator_diesel",
                    "rating": {"value": "2000", "unit": "kW"},
                    "quantity": 1,
                    "spec_section": "263213",
                }
            ],
            "ship_to_region": _REG,
            "accept_default_milestones": True,
        }
    )
    est, ev = _estimate_finding("ITM-GEN")
    ctx = make_context(est_task.model_dump(mode="json")).ctx
    outcome = CoreOutcome(
        mode="pipeline",
        findings=[est],
        evidence={ev.evidence_id: ev},
        data=est_task,
    )
    planned = plan_handoffs(ctx, outcome, "RES-LT-PLAN")
    assert [h.reason_code for h in planned] == ["LT-HO-1", "LT-HO-2", "LT-HO-3"]
