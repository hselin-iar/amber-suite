"""Unit tests for compliance outbound seams & §P.3.8 planning (B7)."""

from __future__ import annotations

from decimal import Decimal

from amber.core.contract import Confidence
from amber.core.contract.finding import Finding
from amber.core.contract.tasks.product_discovery import FindAlternativesTask
from amber.core.contract.tasks.schedule_risk import AssessDeliveryRiskTask
from amber.specialists.compliance.models import (
    ClaimDraft,
    ClaimRecord,
    Identity,
    RuleContext,
    RunState,
)
from amber.specialists.compliance.rules import handoffs
from amber.specialists.compliance.rules.ids import SC_20, SC_HO_1, SC_HO_2


def _verdict_finding(
    fid: str,
    ftype: str,
    *,
    req_id: str = "REQ-1",
    severity: str = "review",
    must_check: bool = True,
    kind: str = "extraction",
) -> Finding:
    return Finding(
        finding_id=fid,
        subject_key=f"SK-{fid}",
        type=ftype,
        statement="test finding",
        severity=severity,  # type: ignore[arg-type]
        values=[],
        confidence=Confidence(
            band="low",
            value=None,
            kind=kind,  # type: ignore[arg-type]
            calibration="uncalibrated",
            method="code",
        ),
        evidence_ids=["EV-1"],
        payload={"requirement_id": req_id, "must_check": must_check},
    )


def test_outbound_seam_builders_validate_against_real_receivers() -> None:
    ho1 = handoffs.build_sc_ho1(
        [{"item_id": "IT-1", "compliance_result_id": "RES-1", "submittal_id": "SUB-1"}],
        ["F-1"],
    )
    assert ho1.mode == "same_run"
    assert ho1.reason_code == SC_HO_1
    sr = AssessDeliveryRiskTask.model_validate(ho1.task)
    assert sr.items[0].compliance_result_id == "RES-1"
    assert sr.schedule_document_id is None

    ho2 = handoffs.build_sc_ho2(
        item_id="IT-1",
        equipment_class="generator_diesel",
        requirement_set_id="RS-1",
        unmet_requirement_ids=["REQ-1"],
        origin_finding_ids=["F-DEV-1"],
    )
    assert ho2.mode == "follow_up"
    assert ho2.reason_code == SC_HO_2
    assert "constraints" not in ho2.task
    pd = FindAlternativesTask.model_validate(ho2.task)
    assert pd.reason == "DEVIATION_FOUND"
    assert pd.constraints is None

    rev = handoffs.build_review_request(["F-1"])
    assert rev.target_specialist == "reviewer_challenger"
    assert rev.task["trigger_codes"] == ["TR-6"]


def test_plan_rules_and_r10_loop_guards() -> None:
    # check_submittal + long_lead + deviation_undisclosed -> SC-HO-1 + SC-HO-2
    rs_sub = RunState(
        tool="compliance.check_submittal",
        task={
            "submittal_id": "SUB-1",
            "long_lead": True,
            "request_alternatives": True,
            "offered_items": [{"item_id": "IT-1"}],
        },
        requirement_set_id="RS-1",
        equipment_class="generator_diesel",
        item_id="IT-1",
    )
    f_undisc = _verdict_finding(
        "F-UNDISC", "verdict_deviation_undisclosed", severity="blocking", kind="judgment"
    )
    ho, ois, chks = handoffs.plan(
        rs_sub,
        findings=[f_undisc],
        result_id="RES-C1",
        rctx=RuleContext(
            size="large",
            rulepack={"handoffs": {"review_request_sizes": {"value": ["large"]}}},
        ),
    )
    assert [h.reason_code for h in ho] == [SC_HO_1, SC_HO_2, "REVIEW_REQUESTED"]
    assert ois == []
    assert chks == []

    # R10 loop guard: schedule_delivery_risk parent blocks SC-HO-1 and SC-HO-2 (SC-20 OI)
    ho_fu, ois_fu, chks_fu = handoffs.plan(
        rs_sub,
        findings=[f_undisc],
        result_id="RES-C2",
        rctx=RuleContext(size="medium", follow_up_parent="schedule_delivery_risk"),
    )
    assert ho_fu == []
    assert len(ois_fu) == 1
    assert ois_fu[0].reason_code == "EVIDENCE_INSUFFICIENT"
    assert not ois_fu[0].blocking
    assert any(c.check_id == SC_20 for c in chks_fu)

    # PD-F1 / Q-4: discovery_candidate / mitigation_candidate never emit SC-HO-1 or SC-HO-2
    rs_pd = RunState(
        tool="compliance.check_candidate",
        task={"origin": "discovery_candidate", "candidate_document_ids": ["DOC-PD"]},
        requirement_set_id="RS-1",
        equipment_class="generator_diesel",
        item_id="IT-1",
    )
    ho_pd, ois_pd, _ = handoffs.plan(
        rs_pd, findings=[f_undisc], result_id="RES-PD", rctx=RuleContext(size="small")
    )
    assert ho_pd == []
    assert ois_pd == []

    # Agreement < 1 on Large triggers REVIEW_REQUESTED
    clm = ClaimRecord(
        claim_id="CLM-1",
        draft=ClaimDraft(
            document_id="DOC-SUB",
            evidence_id="EV-1",
            document_type="SD-03",
            identity=Identity(maker="Cat", model="3516C"),
            parameter="rated_output_power",
            value=Decimal("2000"),
            unit="kW",
        ),
        evidence_rank=3,
        evidence_tier="manufacturer_datasheet",
        admissible=True,
        inadmissible_reason=None,
        extraction_route="text",
        agreement=Decimal("0.66"),
        normalized_value=Decimal("2000"),
        canonical_unit="kW",
        unverified=False,
    )
    from amber.specialists.compliance.models import VerdictResult

    rs_ag = RunState(
        tool="compliance.check_submittal",
        task={"submittal_id": "SUB-2", "offered_items": [{"item_id": "IT-1"}]},
        requirement_set_id="RS-1",
        equipment_class="generator_diesel",
        item_id="IT-1",
        claims={"CLM-1": clm},
        verdicts={
            "PAIR-1": VerdictResult(
                pair_key="PAIR-1",
                requirement_id="REQ-1",
                verdict="compliant",
                governing_claim_id="CLM-1",
                other_claim_ids=[],
                comparison=None,
                declared_ref=None,
                depends_on_judgment=False,
                fired_rules=[],
            )
        },
    )
    f_comp = _verdict_finding("F-COMP", "verdict_compliant", req_id="REQ-1", kind="extraction")
    ho_lg, _, _ = handoffs.plan(
        rs_ag,
        findings=[f_comp],
        result_id="RES-LG",
        rctx=RuleContext(
            size="large",
            rulepack={"handoffs": {"review_request_sizes": {"value": ["large"]}}},
        ),
    )
    assert [h.reason_code for h in ho_lg] == ["REVIEW_REQUESTED"]
