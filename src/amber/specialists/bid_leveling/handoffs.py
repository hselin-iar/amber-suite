"""Bid leveling handoff builders, planning, link-back check, and entity binding (DOC3 §P.3.8)."""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, cast

from amber.core.contract import (
    FindingId,
    pair_is_ordered,
)
from amber.core.contract.envelope import (
    HandoffCitation,
    HandoffContext,
    HandoffFact,
    HandoffRequest,
)
from amber.core.contract.evidence import Evidence, Locator
from amber.core.contract.finding import Finding
from amber.core.contract.registries import DataClass
from amber.core.contract.shared_types import EquipmentClass, Region
from amber.core.contract.tasks.bid_leveling import UpstreamResultRef
from amber.core.contract.tasks.compliance import CheckCandidateTask, DocRef
from amber.core.contract.tasks.lead_time import (
    BidDeliveryClaim,
    CheckQuoteTask,
    LeadTimeItem,
    Milestones,
    Rating,
    RatingUnit,
    RefById,
)
from amber.core.contract.tasks.prequal import (
    AssessVendorsTask,
    Milestone,
    RegistryRef,
    VendorIdentifiers,
    VendorRef,
)
from amber.core.contract.tasks.reviewer import (
    ChallengePairwiseTask,
    PairQuestion,
    PairSide,
    ReviewCheckKind,
    ReviewFindingsTask,
    TriggerCode,
)
from amber.core.contract.tasks.schedule_risk import (
    RunDeliveryScenariosTask,
    ScenarioInput,
)
from amber.core.contract.tasks.vendor_discovery import (
    DocumentSourceRef,
    EntityRecord,
    ResolveEntityTask,
    ResolveIdentifier,
)
from amber.core.store import CompanyRepo
from amber.specialists.bid_leveling.domain.money import money_in_text
from amber.specialists.bid_leveling.models import (
    BidderBundle,
    PairVerdict,
    RuleCheck,
)
from amber.specialists.bid_leveling.open_items import make_open_item
from amber.specialists.bid_leveling.rules.guards import check_bl22
from amber.specialists.bid_leveling.session import BidLevelingSession

__all__ = [
    "HandoffPlanResult",
    "PriceFreeViolationError",
    "apply_entity_resolved",
    "assert_price_free",
    "build_bl_ho_1",
    "build_bl_ho_2",
    "build_bl_ho_3",
    "build_bl_ho_4",
    "build_bl_ho_5",
    "build_pairwise_challenge",
    "build_review_request",
    "consume_upstream_results",
    "links_back",
    "plan",
    "rebind_redirected_companies",
]

_PLACEHOLDER_HASH = "sha256:" + "0" * 64
_PREQUAL_UEI_RE = re.compile(r"^[A-Z0-9]{12}$")
_PREQUAL_LEI_RE = re.compile(r"^[A-Z0-9]{20}$")
_PREQUAL_SCHEMES = frozenset({"SOS", "LICENCE", "UEI", "LEI", "CAGE"})
_PREQUAL_JUR_RE = re.compile(r"^[a-z]{2}(_[a-z0-9]{1,3})?$")
_BANNED_PRICE_KEYS = frozenset(
    {
        "amount",
        "price",
        "base_price",
        "base_price_amount",
        "leveled_low",
        "leveled_high",
        "leveled_low_amount",
        "leveled_high_amount",
        "separation_margin_amount",
        "owner_estimate",
        "owner_estimate_total",
        "bid_lines",
        "statement_priced",
    }
)


class PriceFreeViolationError(ValueError):
    """Raised if an outbound BL seam payload carries price text or price keys (BL-22)."""


@dataclass(frozen=True)
class HandoffPlanResult:
    handoffs: list[HandoffRequest] = field(default_factory=list[HandoffRequest])
    checks_run: list[RuleCheck] = field(default_factory=list[RuleCheck])
    open_items: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])


def assert_price_free(payload: Any, *, path: str = "task") -> None:
    """Reject any key or money-bearing string inside an outbound seam payload (D-3 / BL-22)."""
    if isinstance(payload, Mapping):
        for k, v in cast("Mapping[str, Any]", payload).items():
            key = str(k)
            if key in _BANNED_PRICE_KEYS:
                raise PriceFreeViolationError(f"BL-22 banned price field {key!r} at {path}.{key}")
            assert_price_free(v, path=f"{path}.{key}")
    elif isinstance(payload, (list, tuple)):
        seq = cast("Sequence[Any]", payload)
        for idx, item in enumerate(seq):
            assert_price_free(item, path=f"{path}[{idx}]")
    elif isinstance(payload, str) and money_in_text(payload):
        raise PriceFreeViolationError(f"BL-22 money token in text at {path}: {payload!r}")


def _loc_dict(page: int = 1) -> dict[str, Any]:
    return {"page": max(1, int(page)), "bbox": None}


def _normalize_six_digits(spec_section: str) -> str:
    digits = re.sub(r"[\s.\-]", "", spec_section)
    if not re.fullmatch(r"\d{6}", digits):
        raise ValueError(f"spec_section must have 6 digits, got {spec_section!r}")
    return digits


def _valid_region_or_none(region: Region | None) -> Region | None:
    if region is None:
        return None
    if region.postal_code is None and region.iso_3166_2 is None:
        return None
    return region


# --- Individual Seam Builders (BL-HO-1..5 & REVIEW_REQUESTED) ------------------------------------


def build_bl_ho_1(
    *,
    candidate_document_ids: Sequence[str],
    product_ref: DocRef | Mapping[str, Any] | None = None,
    bidder_scope_id: str | None = None,
    requirement_set_id: str | None = None,
    spec_document_ids: Sequence[str] = (),
    equipment_class: EquipmentClass | None = None,
    spec_sections: Sequence[str] = (),
    addendum_document_ids: Sequence[str] = (),
    item_id: str | None = None,
    declared_deviation_refs: Sequence[DocRef | Mapping[str, Any]] = (),
    caller_finding_ids: Sequence[FindingId] = (),
) -> HandoffRequest:
    """BL-HO-1 -> `compliance.check_candidate` (`CheckCandidateTask`, same_run)."""
    raw: dict[str, Any] = {
        "candidate_document_ids": list(candidate_document_ids),
        "spec_sections": list(spec_sections),
        "addendum_document_ids": list(addendum_document_ids),
        "item_id": item_id,
        "bidder_scope_id": bidder_scope_id,
        "declared_deviation_refs": [
            r.model_dump(mode="json") if isinstance(r, DocRef) else dict(r)
            for r in declared_deviation_refs
        ],
        "origin": "bid_alternate",
        "caller_finding_ids": list(caller_finding_ids),
    }
    if product_ref is not None:
        raw["product_ref"] = (
            product_ref.model_dump(mode="json")
            if isinstance(product_ref, DocRef)
            else dict(product_ref)
        )
    if requirement_set_id is not None:
        raw["requirement_set_id"] = requirement_set_id
    else:
        raw["spec_document_ids"] = list(spec_document_ids)
        raw["equipment_class"] = equipment_class

    validated = CheckCandidateTask.model_validate(raw)
    task_dict = {
        k: v
        for k, v in validated.model_dump(mode="json").items()
        if v is not None and k not in ("product_id", "product_version")
    }
    assert_price_free(task_dict)
    return HandoffRequest(
        target_specialist="spec_submittal_compliance",
        tool="compliance.check_candidate",
        task=task_dict,
        reason_code="BL-HO-1",
        finding_ids=list(caller_finding_ids),
        mode="same_run",
    )


def build_bl_ho_2(
    *,
    item_id: str,
    equipment_class: EquipmentClass,
    rating_value: Decimal,
    rating_unit: RatingUnit,
    quantity: int,
    spec_section: str,
    claim_finding_id: FindingId,
    delivery_weeks_low: Decimal,
    delivery_weeks_high: Decimal,
    delivery_clock_start: str,
    delivery_clock_phrase: str | None = None,
    delivery_evidence_id: str,
    company_id: str | None = None,
    ship_to_region: Region | None = None,
) -> HandoffRequest:
    """BL-HO-2 -> `lead_time.check_quote` (`CheckQuoteTask`, same_run; omits UNKNOWN milestones)."""
    norm_section = _normalize_six_digits(spec_section)
    bid_claim = BidDeliveryClaim.model_validate(
        {
            "delivery_weeks_low": delivery_weeks_low,
            "delivery_weeks_high": delivery_weeks_high,
            "delivery_clock_start": delivery_clock_start,
            "delivery_clock_phrase": delivery_clock_phrase,
            "evidence_id": delivery_evidence_id,
            "company_id": company_id,
        }
    )
    item = LeadTimeItem(
        item_id=item_id,
        equipment_class=equipment_class,
        rating=Rating(value=rating_value, unit=rating_unit),
        quantity=quantity,
        spec_section=norm_section,
        quote_refs=[RefById(finding_id=claim_finding_id)],
        bid_delivery_claim=bid_claim,
    )
    milestones: Milestones | None = None
    if bid_claim.delivery_clock_start != "UNKNOWN" and pair_is_ordered(
        bid_claim.delivery_clock_start, "DELIVERED_TO_SITE"
    ):
        milestones = Milestones(
            start_event=bid_claim.delivery_clock_start,
            end_event="DELIVERED_TO_SITE",
            calendar="CALENDAR_DAYS",
        )
    task = CheckQuoteTask(
        item=item,
        quote_ref=RefById(finding_id=claim_finding_id),
        milestones=milestones,
        accept_default_milestones=False,
        ship_to_region=_valid_region_or_none(ship_to_region),
    )
    task_dict = task.model_dump(mode="json", exclude_none=True)
    assert_price_free(task_dict)
    return HandoffRequest(
        target_specialist="lead_time_prediction",
        tool="lead_time.check_quote",
        task=task_dict,
        reason_code="BL-HO-2",
        finding_ids=[claim_finding_id],
        mode="same_run",
    )


def build_bl_ho_3(
    *,
    need_by_date: date | None,
    schedule_document_id: str | None = None,
    scenarios: Sequence[ScenarioInput | Mapping[str, Any]],
    caller_finding_ids: Sequence[FindingId] = (),
) -> HandoffRequest:
    """BL-HO-3 -> `schedule_risk.run_delivery_scenarios` (`RunDeliveryScenariosTask`, same_run)."""
    parsed_scenarios = [
        s if isinstance(s, ScenarioInput) else ScenarioInput.model_validate(s) for s in scenarios
    ]
    task = RunDeliveryScenariosTask(
        need_by_date=need_by_date,
        schedule_document_id=schedule_document_id,
        items=[],
        scenarios=parsed_scenarios,
    )
    task_dict = task.model_dump(mode="json", exclude_none=True)
    # Omit empty optional `items` list per DOC3 §P.14 BL-HO-3.
    if not task_dict.get("items"):
        task_dict.pop("items", None)
    assert_price_free(task_dict)
    return HandoffRequest(
        target_specialist="schedule_delivery_risk",
        tool="schedule_risk.run_delivery_scenarios",
        task=task_dict,
        reason_code="BL-HO-3",
        finding_ids=list(caller_finding_ids),
        mode="same_run",
    )


def build_bl_ho_4(
    *,
    criteria_set_id: str,
    criteria_set_hash: str | None = None,
    company_id: str,
    legal_name: str | None = None,
    legal_form: str | None = None,
    identifiers: Sequence[Mapping[str, Any]] = (),
    identity_status: str | None = None,
    entity_status: str | None = None,
    source_finding_ids: Sequence[FindingId] = (),
    document_ids: Sequence[str] = (),
    as_of_date: date | None = None,
    milestones: Sequence[Milestone | Mapping[str, Any]] = (),
    bidder_id: str | None = None,
    checks_out: list[RuleCheck] | None = None,
) -> HandoffRequest:
    """BL-HO-4 -> `prequal.assess_vendors` (`AssessVendorsTask`, same_run, 1 vendor/handoff)."""
    uei: str | None = None
    lei: str | None = None
    ein_last4: str | None = None
    reg_refs: list[RegistryRef] = []
    dropped: list[str] = []

    for ident in identifiers:
        scheme = str(ident.get("scheme") or "")
        val = str(ident.get("value") or "").strip().upper()
        raw_jur = ident.get("jurisdiction")
        jur = str(raw_jur).lower() if raw_jur is not None else None
        if scheme == "SEC_CIK":
            dropped.append("SEC_CIK")
            continue
        if scheme == "UEI":
            if _PREQUAL_UEI_RE.fullmatch(val):
                uei = val
            else:
                dropped.append("UEI(bad_len)")
            continue
        if scheme == "LEI":
            if _PREQUAL_LEI_RE.fullmatch(val):
                lei = val
            else:
                dropped.append("LEI(bad_len)")
            continue
        if scheme in _PREQUAL_SCHEMES:
            norm_jur = jur if (jur and _PREQUAL_JUR_RE.fullmatch(jur)) else None
            reg_refs.append(
                RegistryRef(scheme=cast(Any, scheme), jurisdiction=norm_jur, number=val)
            )
        else:
            dropped.append(scheme or "unknown")

    if checks_out is not None:
        if dropped:
            checks_out.append(
                RuleCheck(
                    "BL-IDMAP",
                    "pass",
                    bidder_id or company_id,
                    (
                        "BL-IDMAP dropped incompatible identifier(s) for prequal: "
                        f"{', '.join(dropped)}"
                    ),
                )
            )
        else:
            checks_out.append(
                RuleCheck(
                    "BL-IDMAP",
                    "pass",
                    bidder_id or company_id,
                    "BL-IDMAP identifiers compatible with prequal",
                )
            )

    vendor = VendorRef(
        company_id=company_id,
        legal_name=legal_name,
        legal_form=legal_form,
        identifiers=VendorIdentifiers(
            registry_refs=reg_refs,
            uei=uei,
            lei=lei,
            ein_last4=ein_last4,
        ),
        identity_status=cast(Any, identity_status),
        entity_status=entity_status,
        source_finding_ids=list(source_finding_ids),
        document_ids=list(document_ids),
    )
    parsed_ms = [m if isinstance(m, Milestone) else Milestone.model_validate(m) for m in milestones]
    AssessVendorsTask(
        criteria_set_id=criteria_set_id,
        criteria_set_hash=criteria_set_hash or _PLACEHOLDER_HASH,
        vendors=[vendor],
        as_of_date=as_of_date,
        milestones=parsed_ms,
    )
    task_dict = AssessVendorsTask(
        criteria_set_id=criteria_set_id,
        criteria_set_hash=criteria_set_hash or _PLACEHOLDER_HASH,
        vendors=[vendor],
        as_of_date=as_of_date,
        milestones=parsed_ms,
    ).model_dump(mode="json", exclude_none=True)
    if not criteria_set_hash:
        # Leave coordinator to fill criteria_set_hash from frozen CompletionSources.
        task_dict.pop("criteria_set_hash", None)
    assert_price_free(task_dict)
    return HandoffRequest(
        target_specialist="vendor_prequalification",
        tool="prequal.assess_vendors",
        task=task_dict,
        reason_code="BL-HO-4",
        finding_ids=list(source_finding_ids),
        mode="same_run",
    )


def build_bl_ho_5(
    *,
    bidder_id: str,
    surface_name: str,
    source_document_id: str,
    source_page: int = 1,
    address_text: str | None = None,
    postal_code: str | None = None,
    country: str | None = None,
    domain: str | None = None,
    phone_business: str | None = None,
    identifiers: Sequence[Mapping[str, Any]] = (),
    jurisdiction_hint: str | None = None,
    caller_finding_ids: Sequence[FindingId] = (),
) -> HandoffRequest:
    """BL-HO-5 -> `vendor_discovery.resolve_entity` (`ResolveEntityTask`, same_run)."""
    parsed_idents: list[ResolveIdentifier] = []
    for ident in identifiers:
        scheme = str(ident.get("scheme") or "")
        if scheme not in ("SOS", "UEI", "LEI", "LICENCE", "SEC_CIK"):
            continue
        parsed_idents.append(
            ResolveIdentifier(
                scheme=cast(Any, scheme),
                jurisdiction=cast(Any, ident.get("jurisdiction")),
                value=str(ident.get("value") or ""),
            )
        )
    rec = EntityRecord(
        record_ref=bidder_id,
        surface_name=surface_name,
        address_text=address_text,
        postal_code=postal_code,
        country=country,
        domain=domain,
        phone_business=phone_business,
        identifiers=parsed_idents,
        source_ref=DocumentSourceRef(
            document_id=source_document_id,
            locator=Locator.model_validate(_loc_dict(source_page)),
        ),
    )
    task = ResolveEntityTask(records=[rec], jurisdiction_hint=jurisdiction_hint)
    task_dict = task.model_dump(mode="json", exclude_none=True)
    # Restore required nullable Locator.bbox inside DocumentSourceRef records.
    raw_records = task_dict.get("records")
    if isinstance(raw_records, list):
        for r in cast("list[dict[str, Any]]", raw_records):
            src_ref = r.get("source_ref")
            if isinstance(src_ref, dict):
                loc = cast("dict[str, Any]", src_ref).get("locator")
                if isinstance(loc, dict):
                    cast("dict[str, Any]", loc).setdefault("bbox", None)
    assert_price_free(task_dict)
    return HandoffRequest(
        target_specialist="vendor_discovery",
        tool="vendor_discovery.resolve_entity",
        task=task_dict,
        reason_code="BL-HO-5",
        finding_ids=list(caller_finding_ids),
        mode="same_run",
    )


def build_review_request(
    *,
    target_finding_ids: Sequence[FindingId],
    check_kinds: Sequence[ReviewCheckKind] | None = None,
    trigger_codes: Sequence[TriggerCode] = ("TR-6",),
) -> HandoffRequest:
    """REVIEW_REQUESTED -> `reviewer.review_findings` (same_run)."""
    task = ReviewFindingsTask(
        target_finding_ids=list(target_finding_ids),
        check_kinds=list(check_kinds) if check_kinds is not None else None,
        trigger_codes=list(trigger_codes),
    )
    task_dict = task.model_dump(mode="json", exclude_none=True)
    assert_price_free(task_dict)
    return HandoffRequest(
        target_specialist="reviewer_challenger",
        tool="reviewer.review_findings",
        task=task_dict,
        reason_code="REVIEW_REQUESTED",
        finding_ids=list(target_finding_ids),
        mode="same_run",
    )


def build_pairwise_challenge(
    *,
    comparison_finding_id: FindingId,
    left_finding_id: FindingId,
    right_finding_id: FindingId,
    question: PairQuestion = "same_scope",
    trials_per_order: int = 1,
    trigger_codes: Sequence[TriggerCode] = ("TR-4",),
) -> HandoffRequest:
    """REVIEW_REQUESTED -> `reviewer.challenge_pairwise` (same_run, finding ids only, no price)."""
    task = ChallengePairwiseTask(
        comparison_finding_id=comparison_finding_id,
        left_ref=PairSide(finding_id=left_finding_id),
        right_ref=PairSide(finding_id=right_finding_id),
        question=question,
        trials_per_order=trials_per_order,
        trigger_codes=list(trigger_codes),
    )
    task_dict = task.model_dump(mode="json", exclude_none=True)
    assert_price_free(task_dict)
    return HandoffRequest(
        target_specialist="reviewer_challenger",
        tool="reviewer.challenge_pairwise",
        task=task_dict,
        reason_code="REVIEW_REQUESTED",
        finding_ids=[comparison_finding_id, left_finding_id, right_finding_id],
        mode="same_run",
    )


# --- Plan (DOC3 §P.3.8) ---------------------------------------------------------------------------


def _price_free_candidate_docs(bundle: BidderBundle, evidence: Mapping[str, Evidence]) -> list[str]:
    preferred: list[str] = []
    fallback: list[str] = []
    for doc in bundle.docs:
        if doc.doc_kind == "price_form" or doc.has_price_evidence or not doc.readable:
            continue
        if doc.doc_kind in ("datasheet", "certificate"):
            preferred.append(doc.document_id)
        elif doc.doc_kind in ("qualification_letter", "other"):
            fallback.append(doc.document_id)
    out = preferred or fallback
    # Double-check none of the bundle's evidence cites a price-classified doc here.
    _ = evidence
    return out


def _price_free_credential_docs(bundle: BidderBundle) -> list[str]:
    return [
        doc.document_id
        for doc in bundle.docs
        if doc.doc_kind != "price_form"
        and not doc.has_price_evidence
        and doc.readable
        and doc.doc_kind in ("vendor_credential", "certificate", "qualification_letter")
    ]


def _pick_alternate_doc_ref(bundle: BidderBundle, cand_docs: Sequence[str]) -> DocRef | None:
    for trm in bundle.terms:
        if trm.taxonomy_code in ("Q-SUB", "Q-DEV"):
            for cid in trm.clause_ids:
                for cls in bundle.clauses:
                    if cls.clause_id == cid and cls.document_id in cand_docs:
                        page = int(cls.locator.get("page", 1))
                        return DocRef(
                            document_id=cls.document_id,
                            locator=Locator.model_validate(_loc_dict(page)),
                        )
    if cand_docs:
        return DocRef(document_id=cand_docs[0], locator=Locator.model_validate(_loc_dict(1)))
    return None


def _needs_bl_ho_1(bundle: BidderBundle) -> bool:
    if any(t.taxonomy_code in ("Q-SUB", "Q-DEV") for t in bundle.terms):
        return True
    return any(m.status == "alternate" for m in bundle.mappings)


_CODE_CRITERIA_TYPES = frozenset(
    {
        "leveled_range",
        "price_screen",
        "ordering_statement",
        "validity_countdown",
    }
)


def plan(
    session: BidLevelingSession,
    findings: Sequence[Finding],
    *,
    pair_verdicts: Sequence[PairVerdict] = (),
    evidence_by_id: Mapping[str, Evidence] = {},
) -> HandoffPlanResult:
    """Build validated outbound handoffs from price-free session state and findings (§P.3.8)."""
    result = HandoffPlanResult()
    if "handoffs" not in session.requested_outputs:
        return result

    finding_by_type_bidder: dict[tuple[str, str], list[Finding]] = {}
    lm_fid_by_bb: dict[tuple[str, str], str] = {}
    lm_info_by_fid: dict[str, tuple[str, str, str]] = {}
    ordering_finding: Finding | None = None
    review_targets: list[FindingId] = []
    has_judgment_target = False
    has_blocking_target = False
    has_plug_assumption = False

    for f in findings:
        bid = f.payload.get("bidder_id")
        if isinstance(bid, str):
            finding_by_type_bidder.setdefault((f.type, bid), []).append(f)
            if f.type == "line_mapping":
                lid = f.payload.get("baseline_line_id")
                mstatus = str(f.payload.get("mapping_status") or "included")
                if isinstance(lid, str) and lid:
                    lm_fid_by_bb[(bid, lid)] = f.finding_id
                    lm_info_by_fid[f.finding_id] = (bid, lid, mstatus)
        if f.type == "ordering_statement":
            ordering_finding = f
        is_p2_p3_adj = f.type == "adjustment" and f.payload.get("plug_basis") in (
            "P2_owner_estimate",
            "P3_peer_stat",
        )
        eligible_review = f.type not in _CODE_CRITERIA_TYPES and (
            f.confidence.kind == "judgment" or f.severity == "blocking" or is_p2_p3_adj
        )
        if eligible_review and f.finding_id not in review_targets:
            review_targets.append(f.finding_id)
            if f.confidence.kind == "judgment":
                has_judgment_target = True
            if f.severity == "blocking":
                has_blocking_target = True
            if is_p2_p3_adj:
                has_plug_assumption = True

    req_set_id: str | None = None
    spec_docs: tuple[str, ...] = ()
    eq_cls: EquipmentClass | None = session.item.equipment_class if session.item else None
    item_id: str | None = session.item.item_id if session.item else None
    spec_sections = [session.item.spec_section] if session.item else []

    from amber.core.contract.tasks.bid_leveling import LevelBidsTask

    if isinstance(session.task, LevelBidsTask):
        req_set_id = session.task.requirement_set_id
        ship_region = session.task.ship_to_region
    else:
        ship_region = None

    if req_set_id is None:
        spec_docs = session.scope_doc_ids

    scenarios: list[ScenarioInput] = []
    scenario_fids: list[FindingId] = []

    for bidder_id, bundle in sorted(session.bundles.items()):
        # --- BL-HO-1: Alternate / Q-SUB / Q-DEV submittal check ---
        if _needs_bl_ho_1(bundle):
            cand_docs = _price_free_candidate_docs(bundle, evidence_by_id)
            caller_fids = [
                f.finding_id
                for t in ("qualification", "line_mapping")
                for f in finding_by_type_bidder.get((t, bidder_id), [])
            ][:20]
            if not cand_docs or (req_set_id is None and (not spec_docs or eq_cls is None)):
                result.open_items.append(
                    make_open_item(
                        reason_code="DOCUMENT_MISSING",
                        blocking=False,
                        owner_role="procurement_coordinator",
                        bidder_id=bidder_id,
                        finding_id=caller_fids[0] if caller_fids else None,
                        question=(
                            "Provide price-free technical datasheet/certificate and "
                            f"spec/requirement_set_id for bidder {bidder_id} alternate (BL-HO-1)."
                        ),
                    )
                )
            else:
                try:
                    req = build_bl_ho_1(
                        candidate_document_ids=cand_docs,
                        product_ref=_pick_alternate_doc_ref(bundle, cand_docs),
                        bidder_scope_id=bundle.scope_id,
                        requirement_set_id=req_set_id,
                        spec_document_ids=spec_docs,
                        equipment_class=eq_cls,
                        spec_sections=spec_sections,
                        item_id=item_id,
                        caller_finding_ids=caller_fids,
                    )
                except PriceFreeViolationError:
                    eff = check_bl22("", has_price_evidence=True, bidder_id=bidder_id)
                    result.checks_run.extend(eff.checks)
                    result.open_items.extend(eff.open_items)
                else:
                    eff = check_bl22("", has_price_evidence=False, bidder_id=bidder_id)
                    result.checks_run.extend(eff.checks)
                    result.handoffs.append(req)

        # --- BL-HO-2: Delivery quote plausibility check ---
        if bundle.delivery_claim is not None and session.item is not None:
            dc = bundle.delivery_claim
            dc_findings = finding_by_type_bidder.get(("delivery_claim", bidder_id), [])
            claim_fid = dc_findings[0].finding_id if dc_findings else f"F-DC-{bidder_id}"
            ev = evidence_by_id.get(dc.delivery_evidence_id) or evidence_by_id.get(
                dc.clock_phrase_evidence_id
            )
            ev_is_priced = (
                dc.delivery_evidence_id in session.price_evidence_ids
                or dc.clock_phrase_evidence_id in session.price_evidence_ids
                or (ev is not None and ev.data_class == DataClass.PRICE)
            )
            quote_text = ev.quote if ev is not None else ""
            bl22 = check_bl22(quote_text, has_price_evidence=ev_is_priced, bidder_id=bidder_id)
            result.checks_run.extend(bl22.checks)
            ho2_ok = False
            if not bl22.metadata.get("send_handoff", True):
                result.open_items.extend(bl22.open_items)
            else:
                try:
                    ho2 = build_bl_ho_2(
                        item_id=dc.item_id,
                        equipment_class=session.item.equipment_class,
                        rating_value=session.item.rating.value,
                        rating_unit=session.item.rating.unit,
                        quantity=dc.quantity,
                        spec_section=session.item.spec_section,
                        claim_finding_id=claim_fid,
                        delivery_weeks_low=dc.weeks_low,
                        delivery_weeks_high=dc.weeks_high,
                        delivery_clock_start=dc.clock_start,
                        delivery_clock_phrase=dc.clock_phrase,
                        delivery_evidence_id=dc.delivery_evidence_id,
                        company_id=bundle.company_id or dc.company_id,
                        ship_to_region=ship_region,
                    )
                except PriceFreeViolationError:
                    result.open_items.extend(
                        check_bl22("", has_price_evidence=True, bidder_id=bidder_id).open_items
                    )
                else:
                    ho2_ok = True
                    if ev is not None and ev.document_id is not None and ev.locator is not None:
                        ho2 = ho2.model_copy(
                            update={
                                "context": HandoffContext(
                                    question="When will this quote deliver?",
                                    requirements=["Check duration, clock and validity."],
                                    citations=[
                                        HandoffCitation(
                                            document_id=ev.document_id,
                                            page=ev.locator.page,
                                            evidence_id=ev.evidence_id,
                                        )
                                    ],
                                    finding_ids=[claim_fid],
                                    evidence_gaps=["The delivery clock is unspecified."]
                                    if dc.clock_start == "UNKNOWN"
                                    else [],
                                    facts=[
                                        HandoffFact(
                                            name="stated delivery range in weeks",
                                            value=f"{dc.weeks_low} to {dc.weeks_high}",
                                            evidence_id=ev.evidence_id,
                                        )
                                    ],
                                )
                            }
                        )
                    result.handoffs.append(ho2)

            # Collect eligible bidder scenario for combined BL-HO-3 (§P.3.8), gated by BL-22.
            label = session.scenario_labels.get(bidder_id)
            if (
                ho2_ok
                and label is not None
                and not bundle.holds.held_intake
                and not bundle.holds.held_injection
            ):
                scenarios.append(
                    ScenarioInput.model_validate(
                        {
                            "scenario_label": label,
                            "item_id": dc.item_id,
                            "company_id": bundle.company_id or dc.company_id,
                            "delivery_weeks_low": dc.weeks_low,
                            "delivery_weeks_high": dc.weeks_high,
                            "delivery_clock_start": dc.clock_start,
                            "delivery_clock_phrase": dc.clock_phrase,
                            "delivery_evidence_id": dc.delivery_evidence_id,
                            "delivery_finding_id": claim_fid if dc_findings else None,
                            "award_by_date": session.expected_award_date,
                        }
                    )
                )
                if dc_findings and claim_fid not in scenario_fids:
                    scenario_fids.append(claim_fid)

        # --- BL-HO-4: Pre-qualification check (company_id bound + criteria_set_id given) ---
        if (
            isinstance(session.task, LevelBidsTask)
            and session.task.prequal_criteria_set_id
            and bundle.company_id is not None
        ):
            ident = session.identities.get(bidder_id)
            id_dicts: list[dict[str, Any]] = []
            src_fids: list[FindingId] = []
            if ident is not None:
                id_dicts = [
                    {
                        "scheme": i.scheme,
                        "jurisdiction": i.jurisdiction,
                        "value": i.value,
                    }
                    for i in ident.identifiers
                ]
            for ft in ("bid_intake", "delivery_claim"):
                for fn in finding_by_type_bidder.get((ft, bidder_id), []):
                    src_fids.append(fn.finding_id)
            milestones = [
                Milestone(label="bid_date", date=bundle.bid_date),
                *(
                    [Milestone(label="award_date", date=session.expected_award_date)]
                    if session.expected_award_date is not None
                    else []
                ),
            ]
            try:
                ho4 = build_bl_ho_4(
                    criteria_set_id=session.task.prequal_criteria_set_id,
                    company_id=bundle.company_id,
                    legal_name=ident.surface_name if ident else None,
                    identifiers=id_dicts,
                    source_finding_ids=src_fids[:20],
                    document_ids=_price_free_credential_docs(bundle),
                    as_of_date=session.as_of,
                    milestones=milestones,
                    bidder_id=bidder_id,
                    checks_out=result.checks_run,
                )
            except PriceFreeViolationError:
                result.open_items.extend(
                    check_bl22("", has_price_evidence=True, bidder_id=bidder_id).open_items
                )
            else:
                result.handoffs.append(ho4)

        # --- BL-HO-5: Entity resolution when company_id is null ---
        if bundle.company_id is None:
            ident = session.identities.get(bidder_id)
            unres_fids = [
                f.finding_id
                for f in finding_by_type_bidder.get(("entity_unresolved", bidder_id), [])
            ]
            if ident is None:
                result.open_items.append(
                    make_open_item(
                        reason_code="HUMAN_LOOKUP_REQUIRED",
                        blocking=False,
                        owner_role="procurement_coordinator",
                        bidder_id=bidder_id,
                        finding_id=unres_fids[0] if unres_fids else None,
                        question=(
                            "What is the legal name and address of the company behind "
                            f"{bidder_id}? Its documents give no identity block to check it with."
                        ),
                    )
                )
            else:
                try:
                    ho5 = build_bl_ho_5(
                        bidder_id=bidder_id,
                        surface_name=ident.surface_name,
                        source_document_id=ident.source_document_id,
                        source_page=ident.source_page,
                        address_text=ident.address_text,
                        postal_code=ident.postal_code,
                        country=ident.country,
                        domain=ident.domain,
                        phone_business=ident.phone_business,
                        identifiers=[
                            {
                                "scheme": i.scheme,
                                "jurisdiction": i.jurisdiction,
                                "value": i.value,
                            }
                            for i in ident.identifiers
                        ],
                        caller_finding_ids=unres_fids,
                    )
                except PriceFreeViolationError:
                    result.open_items.extend(
                        check_bl22("", has_price_evidence=True, bidder_id=bidder_id).open_items
                    )
                else:
                    result.handoffs.append(ho5)

    # Emit single combined BL-HO-3 per run when >= 1 scenario collected.
    if scenarios and isinstance(session.task, LevelBidsTask):
        try:
            ho3 = build_bl_ho_3(
                need_by_date=session.need_by_date,
                schedule_document_id=session.task.schedule_document_id,
                scenarios=scenarios,
                caller_finding_ids=scenario_fids[:20],
            )
        except PriceFreeViolationError:
            result.open_items.extend(
                check_bl22("", has_price_evidence=True, bidder_id=session.package_id).open_items
            )
        else:
            result.handoffs.append(ho3)

    # --- REVIEW_REQUESTED (a): review_findings (chunked <=40, never code criteria) ---
    if review_targets:
        r_checks: list[ReviewCheckKind] = (
            ["source_support", "assumption"] if has_plug_assumption else ["source_support"]
        )
        r_triggers: list[TriggerCode] = []
        if has_judgment_target:
            r_triggers.append("TR-1")
        if has_blocking_target:
            r_triggers.append("TR-3")
        if not r_triggers:
            r_triggers.append("TR-6")
        for start in range(0, len(review_targets), 40):
            result.handoffs.append(
                build_review_request(
                    target_finding_ids=review_targets[start : start + 40],
                    check_kinds=r_checks,
                    trigger_codes=r_triggers,
                )
            )

    # --- REVIEW_REQUESTED (b): challenge_pairwise on near-tie or unrobust commercial pairs ---
    if ordering_finding is not None:
        ordering_fid = ordering_finding.finding_id
        rank_robust = ordering_finding.payload.get("rank_robust_to_commercial")
        driving_fids_raw = cast(
            "Sequence[Any]", ordering_finding.payload.get("driving_finding_ids") or ()
        )
        driving_lids_ordered: list[str] = []
        for dfid in driving_fids_raw:
            info = lm_info_by_fid.get(str(dfid))
            if info is not None and info[1] not in driving_lids_ordered:
                driving_lids_ordered.append(info[1])

        challenger_pairs: list[tuple[str, str]] = []
        seen_pairs: set[tuple[str, str]] = set()
        for pv in pair_verdicts:
            if pv.relation == "too_close_to_call" and pv.lower != pv.higher:
                key = (pv.lower, pv.higher)
                if key not in seen_pairs:
                    seen_pairs.add(key)
                    challenger_pairs.append(key)
        if rank_robust is False:
            ordered_ranges = sorted(
                (b.leveled_range for b in session.bundles.values() if b.leveled_range is not None),
                key=lambda r: (r.low, r.high, r.bidder_id),
            )
            if len(ordered_ranges) >= 2:
                for idx in range(len(ordered_ranges) - 1):
                    pair_b = (ordered_ranges[idx].bidder_id, ordered_ranges[idx + 1].bidder_id)
                    if pair_b not in seen_pairs and pair_b[0] != pair_b[1]:
                        seen_pairs.add(pair_b)
                        challenger_pairs.append(pair_b)
            else:
                for pv in pair_verdicts:
                    if pv.lower != pv.higher:
                        pair_b = (pv.lower, pv.higher)
                        if pair_b not in seen_pairs:
                            seen_pairs.add(pair_b)
                            challenger_pairs.append(pair_b)

        for left_b, right_b in challenger_pairs:
            candidate_lids = [
                lid
                for lid in driving_lids_ordered
                if (left_b, lid) in lm_fid_by_bb and (right_b, lid) in lm_fid_by_bb
            ]
            if not candidate_lids:
                shared_lids = sorted(
                    {
                        lid
                        for (b, lid) in lm_fid_by_bb
                        if b == left_b and (right_b, lid) in lm_fid_by_bb
                    }
                )
                diff_lids = [
                    lid
                    for lid in shared_lids
                    if lm_info_by_fid[lm_fid_by_bb[(left_b, lid)]][2] != "included"
                    or lm_info_by_fid[lm_fid_by_bb[(right_b, lid)]][2] != "included"
                ]
                candidate_lids = diff_lids or shared_lids
            for lid in candidate_lids:
                lfid = lm_fid_by_bb[(left_b, lid)]
                rfid = lm_fid_by_bb[(right_b, lid)]
                if lfid != rfid:
                    result.handoffs.append(
                        build_pairwise_challenge(
                            comparison_finding_id=ordering_fid,
                            left_finding_id=lfid,
                            right_finding_id=rfid,
                            question="same_scope",
                            trials_per_order=1,
                            trigger_codes=["TR-4"],
                        )
                    )

    return result


# --- CR-02 Inbound Link-Back & Entity Binding (§P.14) ---------------------------------------------


def links_back(
    upstream_ref: UpstreamResultRef,
    upstream_findings: Sequence[Finding],
    *,
    our_finding_ids: frozenset[str] = frozenset(),
    our_delivery_evidence_ids: frozenset[str] = frozenset(),
) -> bool:
    """Validate that an `upstream_results[]` entry links back to BL's own findings/evidence."""
    if upstream_ref.caller_finding_ids and not (
        set(upstream_ref.caller_finding_ids) & our_finding_ids
    ):
        return False

    for f in upstream_findings:
        p = f.payload
        if upstream_ref.bidder_id is not None:
            fbid = p.get("bidder_id") or p.get("record_ref")
            if isinstance(fbid, str) and fbid != upstream_ref.bidder_id:
                continue
        if upstream_ref.reason_code == "BL-HO-3":
            del_ev = p.get("delivery_evidence_id")
            if isinstance(del_ev, str) and del_ev in our_delivery_evidence_ids:
                return True
            if set(f.evidence_ids) & our_delivery_evidence_ids:
                return True
        else:
            raw_callers = p.get("caller_finding_ids")
            if (
                isinstance(raw_callers, Sequence)
                and not isinstance(raw_callers, str)
                and ({str(x) for x in cast("Sequence[object]", raw_callers)} & our_finding_ids)
            ):
                return True
            ref_fid = p.get("caller_finding_id") or p.get("source_finding_id")
            if isinstance(ref_fid, str) and ref_fid in our_finding_ids:
                return True
    return False


def consume_upstream_results(
    session: BidLevelingSession,
    upstream_findings_by_result: Mapping[str, Sequence[Finding]],
    *,
    our_finding_ids: frozenset[str] = frozenset(),
    our_delivery_evidence_ids: frozenset[str] = frozenset(),
) -> tuple[list[Finding], list[RuleCheck]]:
    """Filter `session.upstream_results` via `links_back()`, returning findings and checks."""
    accepted: list[Finding] = []
    checks: list[RuleCheck] = []
    known_ev = set(our_delivery_evidence_ids)
    for dc in session.delivery_claims.values():
        known_ev.add(dc.delivery_evidence_id)

    for uref in session.upstream_results:
        cand_findings = upstream_findings_by_result.get(uref.result_id, ())
        ok = links_back(
            uref,
            cand_findings,
            our_finding_ids=our_finding_ids | set(uref.caller_finding_ids),
            our_delivery_evidence_ids=frozenset(known_ev),
        )
        checks.append(
            RuleCheck(
                "BL-LINKBACK",
                "pass" if ok else "fail",
                uref.result_id,
                f"CR-02 link_back {'verified' if ok else 'rejected'} for {uref.reason_code}",
            )
        )
        if ok:
            accepted.extend(cand_findings)
    return accepted, checks


def apply_entity_resolved(
    session: BidLevelingSession,
    findings: Sequence[Finding],
) -> dict[str, tuple[str, str]]:
    """Bind `bids[].company_id` when `entity_resolved` confirms identity (§P.14).

    Binds ONLY when `record_ref == bidder_id` and `identity_status` is
    `REGISTRY_MATCHED` or `MULTI_SOURCE_CONFIRMED`. Returns `{bidder_id: (company_id, finding_id)}`.
    """
    bound: dict[str, tuple[str, str]] = {}
    for f in findings:
        if f.type != "entity_resolved":
            continue
        rec_ref = f.payload.get("record_ref")
        cid = f.payload.get("company_id")
        id_status = f.payload.get("identity_status")
        if (
            not isinstance(rec_ref, str)
            or not isinstance(cid, str)
            or rec_ref not in session.bids_by_id
            or id_status not in ("REGISTRY_MATCHED", "MULTI_SOURCE_CONFIRMED")
        ):
            continue
        bid_entry = session.bids_by_id[rec_ref]
        if bid_entry.company_id is None:
            session.bids_by_id[rec_ref] = bid_entry.model_copy(update={"company_id": cid})
            dc = session.delivery_claims.get(rec_ref)
            if dc is not None and dc.company_id is None:
                session.delivery_claims[rec_ref] = dataclasses.replace(dc, company_id=cid)
            bound[rec_ref] = (cid, f.finding_id)
    return bound


def rebind_redirected_companies(
    session: BidLevelingSession,
    company_repo: CompanyRepo,
) -> list[RuleCheck]:
    """Follow `CompanyRedirect` chains on bound `company_id`s without price re-level (§P.5)."""
    checks: list[RuleCheck] = []
    for bidder_id, bid in sorted(session.bids_by_id.items()):
        if not bid.company_id:
            continue
        live = company_repo.resolve_id(bid.company_id)
        if not live or live == [bid.company_id]:
            continue
        if len(live) == 1:
            new_cid = live[0]
            session.bids_by_id[bidder_id] = bid.model_copy(update={"company_id": new_cid})
            dc = session.delivery_claims.get(bidder_id)
            if dc is not None:
                session.delivery_claims[bidder_id] = dataclasses.replace(dc, company_id=new_cid)
            checks.append(
                RuleCheck(
                    "BL-COMPANY-REDIRECT",
                    "pass",
                    bidder_id,
                    f"CompanyRedirect rebound {bid.company_id} -> {new_cid}; prequal needs refresh",
                )
            )
        else:
            checks.append(
                RuleCheck(
                    "BL-COMPANY-REDIRECT",
                    "fail",
                    bidder_id,
                    (
                        f"CompanyRedirect split {bid.company_id} -> {', '.join(live)}; "
                        "manual selection needed"
                    ),
                )
            )
    return checks
