"""Fail-closed outbound handoff builders and planner (DOC3 §P.2.7, §P.3.6)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import Field, ValidationError

from amber.core.contract.base import DocumentId, FindingId, StrictModel
from amber.core.contract.envelope import Finding, HandoffRequest, OpenItem
from amber.core.contract.tasks.lead_time import (
    CheckQuoteTask,
    EstimateLeadTimeTask,
    LeadTimeItem,
    Milestones,
    Rating,
    RefById,
)
from amber.core.contract.tasks.product_discovery import Constraints, FindAlternativesTask
from amber.core.contract.tasks.schedule_risk import (
    DeliveryItem,
    MitigationCode,
    RiskClass,
    ScenarioInput,
)
from amber.core.contract.tasks.vendor_discovery import FindVendorsTask, Need, RegionSpec
from amber.specialists.schedule_risk.config import rulepack_value
from amber.specialists.schedule_risk.ids import (
    REVIEW_REQUESTED,
    SR_HO_1,
    SR_HO_2,
    SR_HO_3,
    SR_HO_4,
    SR_HO_5,
    SR_HO_6,
)
from amber.specialists.schedule_risk.models import LeadTimeView, LinkRecordSet, RegisterRow
from amber.specialists.schedule_risk.open_items import build_open_item

__all__ = [
    "CheckCandidateTask",
    "CheckSubmittalTask",
    "HandoffPlanResult",
    "ReviewFindingsTask",
    "build_review_request",
    "build_sr_ho_1",
    "build_sr_ho_2",
    "build_sr_ho_3",
    "build_sr_ho_4",
    "build_sr_ho_5",
    "build_sr_ho_6",
    "plan_handoffs",
    "to_printed_csi",
]


# TODO(SP9): Replace local compliance/reviewer StrictModel copies after SP9 merges.
class OfferedItemRef(StrictModel):
    item_id: str
    quantity: int | None = Field(default=None, ge=1)


class CheckSubmittalTask(StrictModel):
    """Restated compliance.check_submittal receiver schema (DOC3 §P.2.7)."""

    submittal_id: str
    submittal_revision: str = Field(min_length=1)
    submittal_document_ids: Annotated[list[DocumentId], Field(min_length=1, max_length=20)]
    requirement_set_id: str = Field(min_length=1)
    offered_items: Annotated[list[OfferedItemRef], Field(min_length=1)]
    long_lead: bool = True


class CheckCandidateTask(StrictModel):
    """Restated compliance.check_candidate receiver schema (DOC3 §P.2.7)."""

    requirement_set_id: str = Field(min_length=1)
    product_id: str | None = None
    candidate_document_ids: Annotated[list[DocumentId], Field(min_length=1, max_length=10)]
    origin: Literal["mitigation_candidate"] = "mitigation_candidate"


class ReviewFindingsTask(StrictModel):
    """Restated reviewer.review_findings receiver schema (DOC3 §P.2.7)."""

    target_finding_ids: Annotated[list[FindingId], Field(min_length=1, max_length=40)]
    check_kinds: Annotated[list[Literal["source_support", "assumption"]], Field(min_length=1)]


class HandoffPlanResult(StrictModel):
    """Planned handoffs plus fail-closed open items when a handoff is withheld."""

    handoff_requests: list[HandoffRequest]
    open_items: list[OpenItem]


def to_printed_csi(six_digits: str) -> str:
    """Convert canonical 6-digit CSI ('263213') to spaced printed form ('26 32 13')."""
    if len(six_digits) != 6 or not six_digits.isdigit():
        raise ValueError(f"CSI section must be 6 digits, got {six_digits!r}")
    return f"{six_digits[0:2]} {six_digits[2:4]} {six_digits[4:6]}"


def _default_milestones(pair: Milestones | None = None) -> Milestones:
    if pair is not None:
        return pair
    return Milestones(
        start_event="PO_PLACED", end_event="DELIVERED_TO_SITE", calendar="CALENDAR_DAYS"
    )


def _lead_time_item(item: DeliveryItem) -> LeadTimeItem:
    rating = (
        Rating(value=item.rating.value, unit=item.rating.unit) if item.rating is not None else None
    )
    return LeadTimeItem(
        item_id=item.item_id,
        product_id=item.product_id,
        equipment_class=item.equipment_class,
        rating=rating,
        quantity=item.quantity,  # type: ignore[arg-type]
        spec_section=item.spec_section,
        quote_refs=[],
    )


def _withhold(
    reason_code: str, owner_role: str, needed: str, question: str, fids: Sequence[str]
) -> OpenItem:
    return build_open_item(
        reason_code=reason_code,
        needed=needed,
        from_role=owner_role,
        owner_role=owner_role,
        question=question,
        blocking=False,
        finding_ids=fids,
    )


def build_sr_ho_1(
    item: DeliveryItem,
    *,
    needed_by_date: date | None,
    finding_ids: Sequence[str],
    milestones: Milestones | None = None,
) -> tuple[HandoffRequest | None, OpenItem | None]:
    """Build SR-HO-1 (`lead_time.estimate_lead_time`) or fail closed with EVIDENCE_INSUFFICIENT."""
    missing: list[str] = []
    if item.quantity is None:
        missing.append("quantity")
    if item.equipment_class is None and item.product_id is None:
        missing.append("equipment_class_or_product_id")
    if item.ship_to_region is None:
        missing.append("ship_to_region")
    if missing:
        return None, _withhold(
            "EVIDENCE_INSUFFICIENT",
            "procurement_manager",
            f"{item.item_id}:{','.join(missing)}",
            f"Provide {', '.join(missing)} for {item.item_id} (SR-HO-1 withheld).",
            finding_ids,
        )
    try:
        model = EstimateLeadTimeTask(
            items=[_lead_time_item(item)],
            milestones=_default_milestones(milestones),
            accept_default_milestones=milestones is None,
            needed_by_date=needed_by_date,
            ship_to_region=item.ship_to_region,  # type: ignore[arg-type]
        )
    except ValidationError as exc:
        return None, _withhold(
            "EVIDENCE_INSUFFICIENT",
            "procurement_manager",
            item.item_id,
            f"Lead-time handoff payload rejected for {item.item_id}: {exc.errors()[0]['loc']}",
            finding_ids,
        )
    return (
        HandoffRequest(
            target_specialist="lead_time_prediction",
            tool="lead_time.estimate_lead_time",
            mode="follow_up",
            reason_code=SR_HO_1,
            task=model.model_dump(mode="json", exclude_none=True),
            finding_ids=list(dict.fromkeys(finding_ids)),
        ),
        None,
    )


def build_sr_ho_2(
    item: DeliveryItem,
    scenario: ScenarioInput,
    *,
    quote_document_id: str | None,
    finding_ids: Sequence[str],
    milestones: Milestones | None = None,
) -> tuple[HandoffRequest | None, OpenItem | None]:
    """Build SR-HO-2 (`lead_time.check_quote`) or fail closed with EVIDENCE_INSUFFICIENT."""
    missing: list[str] = []
    if item.quantity is None:
        missing.append("quantity")
    if item.equipment_class is None and item.product_id is None:
        missing.append("equipment_class_or_product_id")
    if scenario.delivery_finding_id is None and quote_document_id is None:
        missing.append("quote_ref")
    if missing:
        return None, _withhold(
            "EVIDENCE_INSUFFICIENT",
            "procurement_manager",
            f"{item.item_id}:{scenario.scenario_label}:{','.join(missing)}",
            f"Provide {', '.join(missing)} for {item.item_id} {scenario.scenario_label} (SR-HO-2).",
            finding_ids,
        )
    ref = (
        RefById(finding_id=scenario.delivery_finding_id)
        if scenario.delivery_finding_id is not None
        else RefById(document_id=quote_document_id)
    )
    try:
        model = CheckQuoteTask(
            item=_lead_time_item(item),
            quote_ref=ref,
            milestones=_default_milestones(milestones),
            accept_default_milestones=milestones is None,
            ship_to_region=item.ship_to_region,
        )
    except ValidationError as exc:
        return None, _withhold(
            "EVIDENCE_INSUFFICIENT",
            "procurement_manager",
            item.item_id,
            f"Quote-check handoff rejected for {item.item_id}: {exc.errors()[0]['loc']}",
            finding_ids,
        )
    return (
        HandoffRequest(
            target_specialist="lead_time_prediction",
            tool="lead_time.check_quote",
            mode="follow_up",
            reason_code=SR_HO_2,
            task=model.model_dump(mode="json", exclude_none=True),
            finding_ids=list(dict.fromkeys(finding_ids)),
        ),
        None,
    )


def build_sr_ho_3(
    item: DeliveryItem,
    *,
    register_row: RegisterRow | None,
    submittal_document_ids: Sequence[str],
    finding_ids: Sequence[str],
) -> tuple[HandoffRequest | None, OpenItem | None]:
    """Build SR-HO-3 (`compliance.check_submittal`) or fail closed with COMPLIANCE_PENDING."""
    missing: list[str] = []
    if not item.requirement_set_id:
        missing.append("requirement_set_id")
    if not (item.submittal_id or (register_row and register_row.submittal_id)):
        missing.append("submittal_id")
    if not (register_row and register_row.revision):
        missing.append("submittal_revision")
    if not submittal_document_ids:
        missing.append("submittal_document_ids")
    if missing:
        return None, _withhold(
            "COMPLIANCE_PENDING",
            "design_reviewer",
            f"{item.item_id}:{','.join(missing)}",
            f"Provide {', '.join(missing)} for submittal {item.item_id} (SR-HO-3 withheld).",
            finding_ids,
        )
    assert register_row is not None
    assert register_row.revision is not None
    submittal_id = item.submittal_id or register_row.submittal_id or item.item_id
    try:
        model = CheckSubmittalTask(
            submittal_id=submittal_id,
            submittal_revision=register_row.revision,
            submittal_document_ids=list(submittal_document_ids),
            requirement_set_id=item.requirement_set_id or "",
            offered_items=[OfferedItemRef(item_id=item.item_id, quantity=item.quantity)],
            long_lead=bool(item.long_lead if item.long_lead is not None else True),
        )
    except ValidationError as exc:
        return None, _withhold(
            "COMPLIANCE_PENDING",
            "design_reviewer",
            item.item_id,
            f"Submittal handoff payload rejected for {item.item_id}: {exc.errors()[0]['loc']}",
            finding_ids,
        )
    return (
        HandoffRequest(
            target_specialist="spec_submittal_compliance",
            tool="compliance.check_submittal",
            mode="follow_up",
            reason_code=SR_HO_3,
            task=model.model_dump(mode="json", exclude_none=True),
            finding_ids=list(dict.fromkeys(finding_ids)),
        ),
        None,
    )


def build_sr_ho_4(
    item: DeliveryItem,
    *,
    needed_by_date: date | None,
    finding_ids: Sequence[str],
) -> tuple[HandoffRequest | None, OpenItem | None]:
    """Build SR-HO-4 (product_discovery.find_alternatives) or fail closed."""
    missing: list[str] = []
    if item.equipment_class is None:
        missing.append("equipment_class")
    if not item.requirement_set_id:
        missing.append("requirement_set_id")
    if missing:
        return None, _withhold(
            "COMPLIANCE_PENDING",
            "design_reviewer",
            f"{item.item_id}:{','.join(missing)}",
            f"Provide {', '.join(missing)} for alternate products ({item.item_id}; SR-HO-4).",
            finding_ids,
        )
    constraints = (
        Constraints(
            quantity=item.quantity,
            destination_region=item.ship_to_region,
            needed_by_date=needed_by_date,
        )
        if item.quantity is not None
        else None
    )
    try:
        model = FindAlternativesTask(
            item_id=item.item_id,
            equipment_class=item.equipment_class,  # type: ignore[arg-type]
            requirement_set_id=item.requirement_set_id,
            reason="SCHEDULE_MITIGATION",
            origin_finding_ids=list(dict.fromkeys(finding_ids)),
            constraints=constraints,
        )
    except ValidationError as exc:
        return None, _withhold(
            "COMPLIANCE_PENDING",
            "design_reviewer",
            item.item_id,
            f"Product-discovery handoff rejected for {item.item_id}: {exc.errors()[0]['loc']}",
            finding_ids,
        )
    return (
        HandoffRequest(
            target_specialist="product_discovery",
            tool="product_discovery.find_alternatives",
            mode="same_run",
            reason_code=SR_HO_4,
            task=model.model_dump(mode="json", exclude_none=True),
            finding_ids=list(dict.fromkeys(finding_ids)),
        ),
        None,
    )


def build_sr_ho_5(
    item: DeliveryItem,
    *,
    finding_ids: Sequence[str],
    rulepack: Mapping[str, Any] | None = None,
) -> tuple[HandoffRequest | None, OpenItem | None]:
    """Build SR-HO-5 (`vendor_discovery.find_vendors`) or fail closed with EVIDENCE_INSUFFICIENT."""
    missing: list[str] = []
    if item.ship_to_region is None:
        missing.append("ship_to_region")
    if item.equipment_class is None and item.trade_code is None and item.spec_section is None:
        missing.append("equipment_class_or_trade_or_spec")
    if missing:
        return None, _withhold(
            "EVIDENCE_INSUFFICIENT",
            "procurement_manager",
            f"{item.item_id}:{','.join(missing)}",
            f"Provide {', '.join(missing)} for alternate vendors ({item.item_id}; SR-HO-5).",
            finding_ids,
        )
    printed_csi = to_printed_csi(item.spec_section) if item.spec_section else None
    is_trade = item.equipment_class is None and item.trade_code is not None
    need_kind: Literal["PRODUCT_CLASS", "TRADE"] = "TRADE" if is_trade else "PRODUCT_CLASS"
    alt_trade_roles = list(
        rulepack_value(rulepack or {}, "alternate_source_roles", default=["SUBCONTRACTOR"])
    )
    roles = alt_trade_roles if is_trade else ["MANUFACTURER", "AUTHORIZED_DISTRIBUTOR"]
    scope_desc = f"Alternate sourcing for item {item.item_id}"
    if item.equipment_class:
        scope_desc += f" ({item.equipment_class})"
    try:
        model = FindVendorsTask(
            need=Need(
                kind=need_kind,
                equipment_class=item.equipment_class if not is_trade else None,
                trade_code=item.trade_code,
                spec_section=printed_csi,
                requirement_set_id=item.requirement_set_id,
                product_id=item.product_id if not is_trade else None,
                scope_summary=scope_desc[:300],
            ),
            region=RegionSpec(anchor=item.ship_to_region),  # type: ignore[arg-type]
            roles=roles,  # type: ignore[arg-type]
            target_count=10,
        )
    except ValidationError as exc:
        return None, _withhold(
            "EVIDENCE_INSUFFICIENT",
            "procurement_manager",
            item.item_id,
            f"Vendor-discovery handoff rejected for {item.item_id}: {exc.errors()[0]['loc']}",
            finding_ids,
        )
    return (
        HandoffRequest(
            target_specialist="vendor_discovery",
            tool="vendor_discovery.find_vendors",
            mode="same_run",
            reason_code=SR_HO_5,
            task=model.model_dump(mode="json", exclude_none=True),
            finding_ids=list(dict.fromkeys(finding_ids)),
        ),
        None,
    )


def build_sr_ho_6(
    item: DeliveryItem,
    *,
    finding_ids: Sequence[str],
) -> tuple[HandoffRequest | None, OpenItem | None]:
    """Build SR-HO-6 (`compliance.check_candidate`) or fail closed with COMPLIANCE_PENDING."""
    missing: list[str] = []
    if not item.requirement_set_id:
        missing.append("requirement_set_id")
    if not item.candidate_document_ids:
        missing.append("candidate_document_ids")
    if missing:
        return None, _withhold(
            "COMPLIANCE_PENDING",
            "design_reviewer",
            f"{item.item_id}:{','.join(missing)}",
            f"Provide {', '.join(missing)} for candidate docs ({item.item_id}; SR-HO-6).",
            finding_ids,
        )
    try:
        model = CheckCandidateTask(
            requirement_set_id=item.requirement_set_id or "",
            product_id=item.candidate_product_id,
            candidate_document_ids=list(item.candidate_document_ids),
            origin="mitigation_candidate",
        )
    except ValidationError as exc:
        return None, _withhold(
            "COMPLIANCE_PENDING",
            "design_reviewer",
            item.item_id,
            f"Candidate compliance handoff rejected for {item.item_id}: {exc.errors()[0]['loc']}",
            finding_ids,
        )
    return (
        HandoffRequest(
            target_specialist="spec_submittal_compliance",
            tool="compliance.check_candidate",
            mode="follow_up",
            reason_code=SR_HO_6,
            task=model.model_dump(mode="json", exclude_none=True),
            finding_ids=list(dict.fromkeys(finding_ids)),
        ),
        None,
    )


def build_review_request(
    findings: Sequence[Finding],
    *,
    size: str = "medium",
) -> tuple[HandoffRequest, ...]:
    """Build REVIEW_REQUESTED handoffs per DOC3 §P.2.7 and §P.3.6."""
    eligible: list[Finding] = []
    for f in findings:
        if (
            (
                f.type == "item_link"
                and (f.confidence.kind == "judgment" or f.confidence.band == "low")
            )
            or f.type == "mitigation_option"
            or (
                size == "large"
                and f.type == "delivery_risk_class"
                and f.payload.get("risk_class") == RiskClass.can_delay_finish.value
            )
        ):
            eligible.append(f)
    if not eligible:
        return ()
    target_ids = list(dict.fromkeys(f.finding_id for f in eligible))
    has_mit = any(f.type == "mitigation_option" for f in eligible)
    check_kinds: list[Literal["source_support", "assumption"]] = (
        ["source_support", "assumption"] if has_mit else ["source_support"]
    )
    requests: list[HandoffRequest] = []
    for start in range(0, len(target_ids), 40):
        batch = target_ids[start : start + 40]
        model = ReviewFindingsTask(target_finding_ids=batch, check_kinds=check_kinds)
        requests.append(
            HandoffRequest(
                target_specialist="reviewer_challenger",
                tool="reviewer.review_findings",
                mode="same_run",
                reason_code=REVIEW_REQUESTED,
                task=model.model_dump(mode="json"),
                finding_ids=batch,
            )
        )
    return tuple(requests)


def plan_handoffs(
    *,
    mode: str,
    size: str,
    items: Sequence[DeliveryItem],
    links_by_item: Mapping[str, LinkRecordSet],
    lead_times_by_item: Mapping[str, LeadTimeView],
    stale_lt_result_ids: set[str],
    compliance_missing_long_lead: set[str],
    need_by_by_item: Mapping[str, date | None],
    register_rows: Mapping[str, RegisterRow],
    findings: Sequence[Finding],
    scenarios: Sequence[ScenarioInput] = (),
    quote_doc_by_evidence: Mapping[str, str] = {},
    mitigation_options_by_item: Mapping[str, Sequence[MitigationCode]] = {},
    rulepack: Mapping[str, Any] | None = None,
) -> HandoffPlanResult:
    """Plan all validated outbound handoffs and fail-closed open items (§P.3.6)."""
    handoffs: list[HandoffRequest] = []
    open_items: list[OpenItem] = []

    findings_by_item: dict[str, list[str]] = {}
    for f in findings:
        iid = f.payload.get("item_id")
        if isinstance(iid, str):
            findings_by_item.setdefault(iid, []).append(f.finding_id)

    for item in items:
        fids = findings_by_item.get(item.item_id, [])
        lt = lead_times_by_item.get(item.item_id)
        need_lt = lt is None or (lt.result_id in stale_lt_result_ids)
        if need_lt:
            ho1, oi1 = build_sr_ho_1(
                item,
                needed_by_date=need_by_by_item.get(item.item_id),
                finding_ids=fids,
            )
            if ho1 is not None:
                handoffs.append(ho1)
            if oi1 is not None:
                open_items.append(oi1)

        if item.item_id in compliance_missing_long_lead:
            reg_row = register_rows.get(item.item_id)
            ho3, oi3 = build_sr_ho_3(
                item,
                register_row=reg_row,
                submittal_document_ids=list(item.procurement_log_document_ids),
                finding_ids=fids,
            )
            if ho3 is not None:
                handoffs.append(ho3)
            if oi3 is not None:
                open_items.append(oi3)

        if mode != "pipeline":
            opts = set(mitigation_options_by_item.get(item.item_id, ()))
            if MitigationCode.ALTERNATE_PRODUCT in opts:
                ho4, oi4 = build_sr_ho_4(
                    item,
                    needed_by_date=need_by_by_item.get(item.item_id),
                    finding_ids=fids,
                )
                if ho4 is not None:
                    handoffs.append(ho4)
                if oi4 is not None:
                    open_items.append(oi4)
            if MitigationCode.ALTERNATE_SOURCE in opts:
                ho5, oi5 = build_sr_ho_5(item, finding_ids=fids, rulepack=rulepack)
                if ho5 is not None:
                    handoffs.append(ho5)
                if oi5 is not None:
                    open_items.append(oi5)
            if item.candidate_document_ids and opts:
                ho6, oi6 = build_sr_ho_6(item, finding_ids=fids)
                if ho6 is not None:
                    handoffs.append(ho6)
                if oi6 is not None:
                    open_items.append(oi6)

    margin = Decimal(str(rulepack_value(rulepack or {}, "sr_ho_2_margin", default="0.25")))
    items_by_id = {item.item_id: item for item in items}
    if mode != "pipeline":
        for sc in scenarios:
            lt = lead_times_by_item.get(sc.item_id)
            item = items_by_id.get(sc.item_id)
            if item is None or lt is None or lt.p50_days <= 0:
                continue
            if sc.delivery_weeks_low is not None and sc.delivery_weeks_high is not None:
                mid_days = (
                    (sc.delivery_weeks_low + sc.delivery_weeks_high) / Decimal("2")
                ) * Decimal("7")
                diff_ratio = abs(mid_days - Decimal(lt.p50_days)) / Decimal(lt.p50_days)
                if diff_ratio > margin:
                    fids = findings_by_item.get(sc.item_id, [])
                    ho2, oi2 = build_sr_ho_2(
                        item,
                        sc,
                        quote_document_id=quote_doc_by_evidence.get(sc.delivery_evidence_id),
                        finding_ids=fids,
                    )
                    if ho2 is not None:
                        handoffs.append(ho2)
                    if oi2 is not None:
                        open_items.append(oi2)

    if mode != "pipeline":
        handoffs.extend(build_review_request(findings, size=size))

    return HandoffPlanResult(handoff_requests=handoffs, open_items=open_items)
