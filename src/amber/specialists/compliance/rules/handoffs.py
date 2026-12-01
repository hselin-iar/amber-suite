"""Compliance outbound seam builders & handoff planner (DOC3 §P.3.8, §P.14)."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from typing import Annotated, Any, Literal, cast

from pydantic import Field

from amber.core.contract import EquipmentClass, FindingId, StrictModel
from amber.core.contract.envelope import HandoffRequest
from amber.core.contract.finding import Finding
from amber.core.contract.registries import OpenItemReason
from amber.core.contract.tasks.product_discovery import FindAlternativesTask
from amber.core.contract.tasks.schedule_risk import AssessDeliveryRiskTask
from amber.specialists.compliance.models import (
    CheckRun,
    OpenItemDraft,
    RuleContext,
    RunState,
)
from amber.specialists.compliance.rules.ids import REVIEW_REQUESTED, SC_20, SC_HO_1, SC_HO_2

__all__ = [
    "ReviewRequestTask",
    "ScHo1Item",
    "ScHo1Task",
    "ScHo2Task",
    "build_review_request",
    "build_sc_ho1",
    "build_sc_ho2",
    "plan",
]


class ScHo1Item(StrictModel):
    item_id: str
    compliance_result_id: str
    submittal_id: str


class ScHo1Task(StrictModel):
    items: Annotated[list[ScHo1Item], Field(min_length=1)]


class ScHo2Task(StrictModel):
    item_id: str
    equipment_class: EquipmentClass
    requirement_set_id: str
    reason: Literal["DEVIATION_FOUND"] = "DEVIATION_FOUND"
    unmet_requirement_ids: Annotated[list[str], Field(min_length=1)]
    origin_finding_ids: list[FindingId] = Field(default_factory=list)


# TODO(SP9): Replace local ReviewRequestTask with tasks/reviewer.py when A10 merges.
class ReviewRequestTask(StrictModel):
    target_finding_ids: Annotated[list[FindingId], Field(min_length=1, max_length=40)]
    trigger_codes: list[Literal["TR-6"]] = Field(default_factory=lambda: ["TR-6"])


def build_sc_ho1(items: list[dict[str, Any]], finding_ids: list[str]) -> HandoffRequest:
    """SC-HO-1 -> `schedule_risk.assess_delivery_risk` (same_run; validated against real model)."""
    payload = ScHo1Task.model_validate({"items": items}).model_dump(mode="json")
    # Validate against the authoritative receiver task model (L-12).
    AssessDeliveryRiskTask.model_validate(payload)
    return HandoffRequest(
        target_specialist="schedule_delivery_risk",
        tool="schedule_risk.assess_delivery_risk",
        task=payload,
        reason_code=SC_HO_1,
        finding_ids=finding_ids,
        mode="same_run",
    )


def build_sc_ho2(
    *,
    item_id: str,
    equipment_class: EquipmentClass,
    requirement_set_id: str,
    unmet_requirement_ids: list[str],
    origin_finding_ids: list[str],
) -> HandoffRequest:
    """SC-HO-2 -> `product_discovery.find_alternatives` (follow_up, constraints omitted)."""
    task = ScHo2Task(
        item_id=item_id,
        equipment_class=equipment_class,
        requirement_set_id=requirement_set_id,
        unmet_requirement_ids=unmet_requirement_ids,
        origin_finding_ids=origin_finding_ids,
    )
    payload = task.model_dump(mode="json")
    # Validate against the authoritative receiver task model (constraints intentionally omitted).
    FindAlternativesTask.model_validate(payload)
    return HandoffRequest(
        target_specialist="product_discovery",
        tool="product_discovery.find_alternatives",
        task=payload,
        reason_code=SC_HO_2,
        finding_ids=origin_finding_ids,
        mode="follow_up",
    )


def build_review_request(target_finding_ids: list[str]) -> HandoffRequest:
    """REVIEW_REQUESTED -> `reviewer.review_findings` (same_run, Large)."""
    task = ReviewRequestTask(target_finding_ids=target_finding_ids)
    return HandoffRequest(
        target_specialist="reviewer_challenger",
        tool="reviewer.review_findings",
        task=task.model_dump(mode="json"),
        reason_code=REVIEW_REQUESTED,
        finding_ids=target_finding_ids,
        mode="same_run",
    )


def plan(
    run_state: RunState,
    *,
    findings: Sequence[Finding],
    result_id: str,
    rctx: RuleContext,
    max_review_targets: int = 40,
) -> tuple[list[HandoffRequest], list[OpenItemDraft], list[CheckRun]]:
    """Plan compliance outbound handoffs per DOC3 §P.3.8 (SC-HO-1, SC-HO-2, REVIEW_REQUESTED)."""
    handoffs: list[HandoffRequest] = []
    open_items: list[OpenItemDraft] = []
    checks: list[CheckRun] = []

    # 1. SC-HO-1: check_submittal + long_lead + adverse/blocking + not loop from schedule_risk
    trigger_types = {
        "verdict_deviation_undisclosed",
        "verdict_missing_evidence",
        "verdict_conflicting_evidence",
    }
    ho1_fids = [
        f.finding_id for f in findings if f.severity == "blocking" or f.type in trigger_types
    ]
    if (
        run_state.tool == "compliance.check_submittal"
        and bool(run_state.task.get("long_lead"))
        and ho1_fids
        and rctx.follow_up_parent != "schedule_delivery_risk"
    ):
        sub_id = str(run_state.task.get("submittal_id") or "")
        offered_raw = run_state.task.get("offered_items")
        offered = cast("list[Any]", offered_raw) if isinstance(offered_raw, list) else []
        ho1_items = [
            {
                "item_id": str(it_map["item_id"]),
                "compliance_result_id": result_id,
                "submittal_id": sub_id,
            }
            for it in offered
            if isinstance(it, dict)
            for it_map in [cast("dict[str, Any]", it)]
            if it_map.get("item_id")
        ]
        if not ho1_items and run_state.item_id:
            ho1_items = [
                {
                    "item_id": run_state.item_id,
                    "compliance_result_id": result_id,
                    "submittal_id": sub_id,
                }
            ]
        if ho1_items and sub_id:
            handoffs.append(build_sc_ho1(ho1_items, ho1_fids))

    # 2. SC-HO-2: deviation or must-check missing + item_id + not from PD discovery/mitigation
    origin = str(run_state.task.get("origin") or "")
    unmet_req_ids: list[str] = []
    origin_fids: list[str] = []
    for f in findings:
        is_dev = f.type in ("verdict_deviation_declared", "verdict_deviation_undisclosed")
        is_must_missing = f.type == "verdict_missing_evidence" and bool(f.payload.get("must_check"))
        if not (is_dev or is_must_missing):
            continue
        rid = f.payload.get("requirement_id")
        if isinstance(rid, str) and rid not in unmet_req_ids:
            unmet_req_ids.append(rid)
        if f.finding_id not in origin_fids:
            origin_fids.append(f.finding_id)

    allow_alt = (
        True
        if run_state.tool == "compliance.check_candidate"
        else bool(run_state.task.get("request_alternatives", True))
    )
    if (
        unmet_req_ids
        and run_state.item_id
        and run_state.requirement_set_id
        and origin not in ("discovery_candidate", "mitigation_candidate")
        and allow_alt
    ):
        if rctx.follow_up_parent is None:
            handoffs.append(
                build_sc_ho2(
                    item_id=run_state.item_id,
                    equipment_class=run_state.equipment_class or "generator_diesel",
                    requirement_set_id=run_state.requirement_set_id,
                    unmet_requirement_ids=unmet_req_ids,
                    origin_finding_ids=origin_fids,
                )
            )
        else:
            # SC-20: depth-1 follow_up refused (R10); raise non-blocking operator open item.
            checks.append(
                CheckRun(
                    check_id=SC_20,
                    result="pass",
                    location=run_state.item_id,
                    message=(
                        "SC-20 suppressed SC-HO-2 follow_up inside child of "
                        f"{rctx.follow_up_parent}"
                    ),
                )
            )
            open_items.append(
                OpenItemDraft(
                    reason_code=OpenItemReason.EVIDENCE_INSUFFICIENT.value,
                    needed=f"Discovery alternatives decision for {run_state.item_id}",
                    from_role="spec_submittal_compliance",
                    question=(
                        f"Alternatives may be wanted for item {run_state.item_id}; "
                        "start a discovery run?"
                    ),
                    answer_schema={"start_discovery": "boolean"},
                    blocking=False,
                    finding_ids=origin_fids,
                    owner_role="procurement_manager",
                )
            )

    # 3. REVIEW_REQUESTED: configured sizes (default ["large"]) + judgment or agreement < 1
    rp_sizes = (
        rctx.rulepack.get("handoffs", {}).get("review_request_sizes", {}).get("value", ["large"])
    )
    allowed_sizes = (
        {str(s) for s in cast("list[Any]", rp_sizes)} if isinstance(rp_sizes, list) else {"large"}
    )
    if rctx.size in allowed_sizes:
        low_agreement_reqs = {
            v.requirement_id
            for v in run_state.verdicts.values()
            if (
                v.governing_claim_id
                and v.governing_claim_id in run_state.claims
                and run_state.claims[v.governing_claim_id].agreement < Decimal("1")
            )
        }
        target_ids: list[FindingId] = []
        for f in findings:
            rid = f.payload.get("requirement_id")
            low_ag = isinstance(rid, str) and rid in low_agreement_reqs
            if f.confidence.kind == "judgment" or low_ag:
                if f.finding_id not in target_ids:
                    target_ids.append(f.finding_id)
                if len(target_ids) >= max_review_targets:
                    break
        if target_ids:
            handoffs.append(build_review_request(target_ids))

    return handoffs, open_items, checks
