"""Build outbound discovery handoffs from verified findings."""

from collections.abc import Mapping, Sequence

from amber.core.contract import Evidence, Finding, HandoffRequest
from amber.core.contract.tasks.vendor_discovery import (
    EntityStatus,
    IdentityStatus,
    PrequalRegistryRef,
    PrequalVendorIdentifiers,
    PrequalVendorRef,
    VendorCandidatePayload,
)
from amber.core.specialist import RunContext
from amber.core.store import ParentRef, Ref, Staleness


def build_prequal_handoff(
    findings: Sequence[tuple[str, VendorCandidatePayload]],
    *,
    resolved_finding_ids: Mapping[str, str] | None = None,
) -> tuple[HandoffRequest, ...]:
    candidates = sorted(findings, key=lambda item: (item[1].rank, item[1].company_id))
    vendors: dict[str, PrequalVendorRef] = {}
    for finding_id, candidate in candidates:
        if candidate.entity_status == EntityStatus.INACTIVE_PER_REGISTRY:
            continue
        if candidate.company_id in vendors:
            continue
        refs = [
            PrequalRegistryRef(scheme=ref.scheme, jurisdiction=ref.jurisdiction, number=ref.number)
            for ref in candidate.registry_refs
            if ref.scheme in ("SOS", "LICENCE", "CAGE")
        ]
        source_ids = [finding_id]
        if candidate.gap_finding_id:
            source_ids.append(candidate.gap_finding_id)
        resolved = (resolved_finding_ids or {}).get(candidate.company_id)
        if resolved:
            source_ids.append(resolved)
        vendors[candidate.company_id] = PrequalVendorRef(
            company_id=candidate.company_id,
            legal_name=candidate.legal_name,
            legal_form=candidate.legal_form,
            identity_status=IdentityStatus(candidate.identity_status),
            entity_status=candidate.entity_status.value,
            identifiers=PrequalVendorIdentifiers(
                registry_refs=refs, uei=candidate.uei, lei=candidate.lei
            ),
            source_finding_ids=list(dict.fromkeys(source_ids)),
        )
    ordered = list(vendors.values())
    handoffs: list[HandoffRequest] = []
    for start in range(0, len(ordered), 25):
        batch = ordered[start : start + 25]
        handoffs.append(
            HandoffRequest(
                target_specialist="vendor_prequalification",
                tool="prequal.assess_vendors",
                mode="same_run",
                reason_code="VD-HO-1",
                task={
                    "vendors": [
                        vendor.model_dump(mode="json", exclude_none=True) for vendor in batch
                    ]
                },
                finding_ids=list(
                    dict.fromkeys(fid for vendor in batch for fid in vendor.source_finding_ids)
                ),
            )
        )
    return tuple(handoffs)


def build_review_handoff(findings: Sequence[Finding]) -> tuple[HandoffRequest, ...]:
    eligible = list(
        dict.fromkeys(
            item.finding_id
            for item in findings
            if item.type == "vendor_discovery.vendor_candidate"
            and item.confidence.kind == "judgment"
        )
    )
    return tuple(
        HandoffRequest(
            target_specialist="reviewer_challenger",
            tool="reviewer.review_findings",
            mode="same_run",
            reason_code="REVIEW_REQUESTED",
            task={"target_finding_ids": batch, "check_kinds": ["source_support"]},
            finding_ids=batch,
        )
        for start in range(0, len(eligible), 40)
        if (batch := eligible[start : start + 40])
    )


async def record_vd_edges(
    staleness: Staleness,
    ctx: RunContext,
    findings: Sequence[Finding],
    evidence: Mapping[str, Evidence],
    *,
    registry_parents: Mapping[str, Sequence[ParentRef]] | None = None,
) -> None:
    """Record DOC3-VD §P.5 staleness edges (snapshot, config, docs, receipts, registry)."""
    base_parents: list[ParentRef] = [
        ParentRef(f"rulepack:{ctx.rulepack.id}", "config", ctx.rulepack.hash),
        ParentRef(f"jurisdiction:{ctx.jurisdiction.id}", "config", ctx.jurisdiction.hash),
    ]
    if ctx.request.snapshot_id:
        base_parents.append(ParentRef(ctx.request.snapshot_id, "snapshot", ctx.request.snapshot_id))

    for finding in findings:
        parents = list(base_parents)
        company_id = finding.payload.get("company_id")
        if registry_parents and isinstance(company_id, str):
            parents.extend(registry_parents.get(company_id, ()))
        for eid in finding.evidence_ids:
            ev = evidence.get(eid)
            if ev is None:
                continue
            if ev.document_id and ev.document_version_hash:
                parents.append(ParentRef(ev.document_id, "document", ev.document_version_hash))
            if ev.fetch_receipt_id:
                parents.append(ParentRef(ev.fetch_receipt_id, "fetch_receipt", ev.content_hash))
        await staleness.record_edges(Ref(finding.finding_id, "finding"), parents)
