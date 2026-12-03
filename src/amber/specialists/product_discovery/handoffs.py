"""Build product discovery handoffs against the published receiver contracts."""

from base64 import b32encode
from collections.abc import Sequence
from hashlib import sha256

from amber.core.contract import Evidence, Finding, HandoffRequest, StrictModel
from amber.core.contract.tasks.compliance import CheckCandidateTask
from amber.core.contract.tasks.lead_time import EstimateLeadTimeTask
from amber.core.contract.tasks.product_discovery import (
    CandidateProductPayload,
    FindAlternativesTask,
    PdHo1Task,
    PdHo2Item,
    PdHo2MakerRef,
    PdHo2Rating,
    PdHo2Task,
    PdHo3DocRef,
    PdHo3Record,
    PdHo3Task,
    PdHo3UrlRef,
    PdHo4Need,
    PdHo4Region,
    PdHo4Task,
)
from amber.core.contract.tasks.reviewer import ReviewFindingsTask
from amber.core.contract.tasks.vendor_discovery import FindVendorsTask, ResolveEntityTask

from .domain.normalize import normalize_text

_VERIFIED = {"VERIFIED_USER_DOCUMENT", "VERIFIED_MAKER_DOMAIN", "VERIFIED_REGISTRY"}


def _payload(mirror: StrictModel, receiver: type[StrictModel]) -> dict[str, object]:
    receiver.model_validate_json(mirror.model_dump_json())
    return mirror.model_dump(mode="python")


def build_pd_ho_1(
    candidate: CandidateProductPayload, task: FindAlternativesTask, finding_ids: list[str]
) -> HandoffRequest | None:
    if (
        not task.requirement_set_id
        or candidate.identity_status not in _VERIFIED
        or candidate.source_kind not in {"USER_DOCUMENT", "MAKER_PAGE"}
    ):
        return None
    mirror = PdHo1Task(
        requirement_set_id=task.requirement_set_id,
        item_id=task.item_id,
        product_id=candidate.product_id,
        product_version=candidate.product_version,
        candidate_document_ids=[candidate.source_document_id],
        origin="mitigation_candidate"
        if task.reason == "SCHEDULE_MITIGATION"
        else "discovery_candidate",
        caller_finding_ids=finding_ids,
    )
    return HandoffRequest(
        target_specialist="spec_submittal_compliance",
        tool="compliance.check_candidate",
        task=_payload(mirror, CheckCandidateTask),
        reason_code="PD-HO-1",
        finding_ids=finding_ids,
    )


def build_pd_ho_2(
    candidate: CandidateProductPayload,
    task: FindAlternativesTask,
    *,
    rating: PdHo2Rating | None = None,
    delivery_finding_id: str | None = None,
    large: bool = False,
) -> HandoffRequest | None:
    constraints = task.constraints
    if (
        candidate.identity_status not in _VERIFIED
        or task.reason == "SCHEDULE_MITIGATION"
        or constraints is None
        or constraints.destination_region is None
        or not (large or delivery_finding_id or "LEAD_TIME" in task.requested_followups)
    ):
        return None
    refs = [PdHo2MakerRef(finding_id=delivery_finding_id)] if delivery_finding_id else []
    mirror = PdHo2Task(
        items=[
            PdHo2Item(
                item_id=task.item_id,
                product_id=candidate.product_id,
                equipment_class=task.equipment_class,
                rating=rating,
                quantity=constraints.quantity,
                spec_section=task.spec_ref.section.split(".", 1)[0] if task.spec_ref else None,
                maker_evidence_refs=refs,
            )
        ],
        needed_by_date=constraints.needed_by_date,
        ship_to_region=constraints.destination_region,
    )
    return HandoffRequest(
        target_specialist="lead_time_prediction",
        tool="lead_time.estimate_lead_time",
        task=_payload(mirror, EstimateLeadTimeTask),
        reason_code="PD-HO-2",
        finding_ids=[delivery_finding_id] if delivery_finding_id else [],
    )


def build_pd_ho_3(
    candidates: Sequence[tuple[CandidateProductPayload, Evidence]],
) -> HandoffRequest | None:
    makers: dict[str, PdHo3Record] = {}
    for candidate, evidence in candidates:
        if (
            candidate.company_id
            or candidate.identity_status not in _VERIFIED
            or not evidence.verified
            or evidence.evidence_id != candidate.verify_span_evidence_id
            or evidence.document_id != candidate.source_document_id
        ):
            continue
        source: PdHo3UrlRef | PdHo3DocRef
        if (
            candidate.source_kind == "MAKER_PAGE"
            and evidence.url
            and evidence.fetch_receipt_id
            and evidence.fetch_receipt_id == candidate.fetch_receipt_id
        ):
            source = PdHo3UrlRef(url=evidence.url)
        elif candidate.source_kind == "USER_DOCUMENT" and evidence.document_id and evidence.locator:
            source = PdHo3DocRef(document_id=evidence.document_id, locator=evidence.locator)
        else:
            continue
        key = normalize_text(candidate.maker_entity_text)
        if not key or key in makers:
            continue
        digest = b32encode(sha256(key.encode()).digest()).decode("ascii")[:12]
        makers[key] = PdHo3Record(
            record_ref=f"MK-{digest}",
            surface_name=candidate.maker_entity_text,
            domain=candidate.maker_domain if isinstance(source, PdHo3UrlRef) else None,
            source_ref=source,
        )
    if not makers:
        return None
    mirror = PdHo3Task(records=list(makers.values()))
    return HandoffRequest(
        target_specialist="vendor_discovery",
        tool="vendor_discovery.resolve_entity",
        task=_payload(mirror, ResolveEntityTask),
        reason_code="PD-HO-3",
        finding_ids=[],
    )


def build_pd_ho_4(
    candidate: CandidateProductPayload, task: FindAlternativesTask, *, large: bool = False
) -> HandoffRequest | None:
    constraints = task.constraints
    if (
        candidate.identity_status not in _VERIFIED
        or (not large and "SUPPLIERS" not in task.requested_followups)
        or constraints is None
        or constraints.destination_region is None
    ):
        return None
    mirror = PdHo4Task(
        need=PdHo4Need(
            equipment_class=task.equipment_class,
            product_id=candidate.product_id,
            maker_entity_text=None if candidate.company_id else candidate.maker_entity_text,
            maker_company_id=candidate.company_id,
            maker_domain=candidate.maker_domain,
            spec_section=task.spec_ref.section if task.spec_ref else None,
            requirement_set_id=task.requirement_set_id,
            scope_summary=task.equipment_class.replace("_", " "),
        ),
        region=PdHo4Region(anchor=constraints.destination_region),
    )
    return HandoffRequest(
        target_specialist="vendor_discovery",
        tool="vendor_discovery.find_vendors",
        task=_payload(mirror, FindVendorsTask),
        reason_code="PD-HO-4",
        finding_ids=[],
    )


def build_pd_ho_5(findings: Sequence[Finding]) -> HandoffRequest | None:
    """PD-HO-5 (`REVIEW_REQUESTED`) for judgment supersession or tied completeness."""
    stale_targets = [
        f.finding_id
        for f in findings
        if f.type == "product_discovery.stale_maker_document"
        and f.freshness == "fresh"
        and f.evidence_ids
        and f.confidence.kind == "judgment"
    ]
    by_score: dict[tuple[str, int], list[str]] = {}
    for f in findings:
        if (
            f.type != "product_discovery.candidate_completeness"
            or f.freshness != "fresh"
            or not f.evidence_ids
        ):
            continue
        pct = f.payload.get("completeness_pct")
        unk = f.payload.get("unknown_count")
        if pct is None or unk is None:
            continue
        by_score.setdefault((str(pct), int(unk)), []).append(f.finding_id)
    tie_targets = [fid for group in by_score.values() if len(group) >= 2 for fid in group]
    target_ids = list(dict.fromkeys([*stale_targets, *tie_targets]))[:40]
    if not target_ids:
        return None
    validated = ReviewFindingsTask.model_validate(
        {"target_finding_ids": target_ids, "check_kinds": ["source_support"]}
    ).model_dump(mode="json", exclude_none=True)
    return HandoffRequest(
        target_specialist="reviewer_challenger",
        tool="reviewer.review_findings",
        mode="same_run",
        reason_code="REVIEW_REQUESTED",
        task=validated,
        finding_ids=target_ids,
    )
