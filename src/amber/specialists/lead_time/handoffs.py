"""Lead-time outbound seam builders and handoff planner (DOC3-LT §P.2.6, §P.14)."""

from __future__ import annotations

import importlib
import re
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import Field

from amber.core.agent import CoreOutcome
from amber.core.contract import Evidence, Finding, HandoffRequest, StrictModel
from amber.core.contract.tasks.lead_time import CheckQuoteTask, EstimateLeadTimeTask, LeadTimeItem
from amber.core.contract.tasks.product_discovery import RATING_UNIT_ALIASES, ResolveProductTask
from amber.core.contract.tasks.reviewer import CheckKind, ReviewFindingsTask
from amber.core.contract.tasks.vendor_discovery import FindVendorsTask
from amber.core.specialist import RunContext
from amber.specialists.lead_time.domain.classify import to_printed_csi
from amber.specialists.lead_time.domain.provenance import request_origin

__all__ = [
    "build_lt_ho_1",
    "build_lt_ho_2",
    "build_lt_ho_3",
    "build_review_request",
    "plan_handoffs",
]

_CSI_PRINTED = re.compile(r"^\d{2} \d{2} \d{2}$")
_CSI_SIX = re.compile(r"^\d{6}$")
_MAX_REVIEW_TARGETS = 40
_ASSUMPTION_TYPES = frozenset({"lead_time.quote_optimistic", "lead_time.quote_conflict"})
_SUPPORT_TYPES = frozenset({"lead_time.evidence_conflict"})


class _LtHo1Item(StrictModel):
    item_id: str = Field(min_length=1, max_length=64)
    lead_time_result_id: str = Field(min_length=1, max_length=64)


class _LtHo1Task(StrictModel):
    items: list[_LtHo1Item] = Field(min_length=1)


def _printed_section(raw: str | None) -> str | None:
    if not raw:
        return None
    head = raw.split(".", 1)[0].strip()
    if _CSI_SIX.fullmatch(head):
        return to_printed_csi(head)
    if _CSI_PRINTED.fullmatch(head):
        return head
    digits = "".join(ch for ch in head if ch.isdigit())
    if len(digits) >= 6:
        return to_printed_csi(digits[:6])
    return None


def _is_schedule_followup(ctx: RunContext) -> bool:
    if ctx.follow_up_parent == "schedule_delivery_risk" or ctx.depth > 0:
        return True
    origin = request_origin(
        ctx.request.caller, ctx.request.correlation_id, follow_up_marker="follow_up"
    )
    return origin == "schedule_risk_follow_up"


def build_lt_ho_1(
    ctx: RunContext, result_id: str, findings: Sequence[Finding]
) -> HandoffRequest | None:
    """LT-HO-1 -> `schedule_delivery_risk` (D-7 suppressed inside follow-up runs)."""
    if _is_schedule_followup(ctx):
        return None
    estimates = [
        f
        for f in findings
        if f.type == "lead_time.lead_time_estimate" and isinstance(f.payload.get("item_id"), str)
    ]
    if not estimates:
        return None
    seen: set[str] = set()
    items: list[dict[str, str]] = []
    finding_ids: list[str] = []
    for f in estimates:
        item_id = str(f.payload["item_id"])
        finding_ids.append(f.finding_id)
        if item_id in seen:
            continue
        seen.add(item_id)
        items.append({"item_id": item_id, "lead_time_result_id": result_id})
    validated = _LtHo1Task.model_validate({"items": items}).model_dump(mode="json")
    try:
        mod = importlib.import_module("amber.core.contract.tasks.schedule_risk")
    except ImportError:
        mod = None
    if mod is not None and hasattr(mod, "AssessDeliveryRiskTask"):
        mod.AssessDeliveryRiskTask.model_validate(validated)
    return HandoffRequest(
        target_specialist="schedule_delivery_risk",
        tool="schedule_risk.assess_delivery_risk",
        mode="same_run",
        reason_code="LT-HO-1",
        task=validated,
        finding_ids=finding_ids,
    )


def build_lt_ho_2(
    task: EstimateLeadTimeTask, result_id: str, findings: Sequence[Finding]
) -> HandoffRequest | None:
    """LT-HO-2 -> `vendor_discovery.find_vendors` (`FindVendorsTask`, strict)."""
    estimates = [
        f
        for f in findings
        if f.type == "lead_time.lead_time_estimate" and isinstance(f.payload.get("item_id"), str)
    ]
    if not estimates:
        return None
    released_items = {str(f.payload["item_id"]) for f in estimates}
    item = next((cand for cand in task.items if cand.item_id in released_items), None)
    if item is None:
        return None
    rating_part = f" {item.rating.value}{item.rating.unit}" if item.rating is not None else ""
    scope_summary = f"{item.equipment_class}{rating_part}"[:300]
    raw_task: dict[str, Any] = {
        "need": {
            "kind": "PRODUCT_CLASS",
            "equipment_class": item.equipment_class,
            "product_id": item.product_id,
            "spec_section": _printed_section(item.spec_section),
            "scope_summary": scope_summary,
        },
        "region": {"anchor": task.ship_to_region.model_dump(mode="json", exclude_none=True)},
        "roles": ["MANUFACTURER", "AUTHORIZED_DISTRIBUTOR"],
        "target_count": 10,
        "context": {"upstream_result_ids": [result_id]},
    }
    validated = FindVendorsTask.model_validate(raw_task).model_dump(mode="json", exclude_none=True)
    return HandoffRequest(
        target_specialist="vendor_discovery",
        tool="vendor_discovery.find_vendors",
        mode="same_run",
        reason_code="LT-HO-2",
        task=validated,
        finding_ids=[f.finding_id for f in estimates],
    )


def _source_ref_for_item(
    item: LeadTimeItem, findings: Sequence[Finding], evidence: Mapping[str, Evidence]
) -> dict[str, Any] | None:
    for qref in item.quote_refs:
        if qref.finding_id:
            return {"finding_id": qref.finding_id}
        if qref.document_id:
            ev = next(
                (
                    row
                    for row in evidence.values()
                    if row.document_id == qref.document_id and row.locator is not None
                ),
                None,
            )
            if ev is not None and ev.locator is not None:
                return {
                    "document_id": qref.document_id,
                    "locator": ev.locator.model_dump(mode="json"),
                }
    for f in findings:
        if f.payload.get("item_id") == item.item_id:
            return {"finding_id": f.finding_id}
    return None


def build_lt_ho_3(
    task: CheckQuoteTask | EstimateLeadTimeTask,
    findings: Sequence[Finding],
    evidence: Mapping[str, Evidence],
) -> HandoffRequest | None:
    """LT-HO-3 -> `product_discovery.resolve_product` (`ResolveProductTask`)."""
    items = task.items if isinstance(task, EstimateLeadTimeTask) else [task.item]
    unresolved = [item for item in items if not item.product_id]
    if not unresolved:
        return None
    mentions: list[dict[str, Any]] = []
    ref_findings: list[str] = []
    primary: LeadTimeItem | None = None
    for item in unresolved:
        source_ref = _source_ref_for_item(item, findings, evidence)
        if source_ref is None:
            continue
        if primary is None:
            primary = item
        if "finding_id" in source_ref:
            ref_findings.append(str(source_ref["finding_id"]))
        base_label = item.equipment_class or item.equipment_subclass or item.item_id
        free_text_raw = (
            f"{base_label} {item.rating.value}{item.rating.unit}"
            if item.rating is not None
            else base_label
        )
        mentions.append(
            {
                "mention_id": item.item_id,
                "free_text": free_text_raw[:300],
                "source_ref": source_ref,
            }
        )
        if len(mentions) >= 20:
            break
    if not mentions or primary is None:
        return None
    rating: dict[str, Any] | None = None
    if primary.rating is not None and primary.rating.unit in RATING_UNIT_ALIASES:
        rating = {"value": str(primary.rating.value), "unit_ucum": primary.rating.unit}
    raw_task: dict[str, Any] = {
        "mentions": mentions,
        "equipment_class": primary.equipment_class,
    }
    if (section := _printed_section(primary.spec_section)) is not None:
        raw_task["spec_section"] = section
    if rating is not None:
        raw_task["rating"] = rating
    validated = ResolveProductTask.model_validate(raw_task).model_dump(
        mode="json", exclude_unset=True
    )
    return HandoffRequest(
        target_specialist="product_discovery",
        tool="product_discovery.resolve_product",
        mode="same_run",
        reason_code="LT-HO-3",
        task=validated,
        finding_ids=list(dict.fromkeys(ref_findings)),
    )


def build_review_request(findings: Sequence[Finding]) -> HandoffRequest | None:
    """REVIEW_REQUESTED -> `reviewer.review_findings` (`ReviewFindingsTask`)."""
    target_ids: list[str] = []
    kinds: set[CheckKind] = set()
    for f in findings:
        if f.freshness != "fresh" or not f.evidence_ids:
            continue
        if f.type in _SUPPORT_TYPES:
            kinds.add("source_support")
        elif f.type in _ASSUMPTION_TYPES:
            kinds.add("assumption")
        else:
            continue
        if f.finding_id not in target_ids:
            target_ids.append(f.finding_id)
        if len(target_ids) >= _MAX_REVIEW_TARGETS:
            break
    if not target_ids:
        return None
    check_kinds = sorted(kinds) if kinds else None
    validated = ReviewFindingsTask.model_validate(
        {"target_finding_ids": target_ids, "check_kinds": check_kinds}
    ).model_dump(mode="json", exclude_none=True)
    return HandoffRequest(
        target_specialist="reviewer_challenger",
        tool="reviewer.review_findings",
        mode="same_run",
        reason_code="REVIEW_REQUESTED",
        task=validated,
        finding_ids=target_ids,
    )


def plan_handoffs(ctx: RunContext, outcome: CoreOutcome, result_id: str) -> list[HandoffRequest]:
    """Build outbound LT handoffs from the released outcome."""
    if outcome.status in {"blocked", "error"} or not outcome.findings:
        return []
    task_obj = getattr(outcome.data, "task", outcome.data)
    handoffs: list[HandoffRequest] = []
    if isinstance(task_obj, EstimateLeadTimeTask):
        for candidate in (
            build_lt_ho_1(ctx, result_id, outcome.findings),
            build_lt_ho_2(task_obj, result_id, outcome.findings),
            build_lt_ho_3(task_obj, outcome.findings, outcome.evidence),
        ):
            if candidate is not None:
                handoffs.append(candidate)
    elif (
        isinstance(task_obj, CheckQuoteTask)
        and (ho3 := build_lt_ho_3(task_obj, outcome.findings, outcome.evidence)) is not None
    ):
        handoffs.append(ho3)
    if (review := build_review_request(outcome.findings)) is not None:
        handoffs.append(review)
    return handoffs
