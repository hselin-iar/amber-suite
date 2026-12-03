"""Scoped document access for the pre-qualification pipeline."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal

from pydantic import Field, ValidationError

from amber.core.contract import DataClass, Evidence, EvidenceSide, EvidenceTier, StrictModel, ids
from amber.core.contract.tasks.prequal import RegistryChecks, VendorRef
from amber.core.specialist import RunContext
from amber.core.store import ScopeViolation
from amber.specialists.prequal.prepass.classify_guess import FormLayout
from amber.specialists.prequal.prepass.runner import PrepassResult, run_prepass


def read_vendor_prepasses(
    ctx: RunContext,
    document_ids: Sequence[str],
    layouts: Sequence[FormLayout],
) -> tuple[PrepassResult, ...]:
    documents = set(ctx.request.document_ids)
    if not set(document_ids) <= documents:
        raise ScopeViolation("Vendor documents must be listed on the assessment request")
    results: list[PrepassResult] = []
    for document_id in dict.fromkeys(document_ids):
        document = ctx.docs.document(document_id)
        if document.scope_id != ctx.store.write_scope:
            raise ScopeViolation(
                "Assessment documents must belong to the writable assessment scope"
            )
        if document.doc_type != DataClass.PRICE:
            results.append(run_prepass(ctx, document_id, layouts))
    return tuple(results)


_SAM_EXCLUSIONS = "sam_exclusions"


class ExclusionRow(StrictModel):
    snapshot_id: str = Field(min_length=1)
    record_ref: str = Field(min_length=1)
    content_hash: str = Field(min_length=1)
    uei: str = Field(pattern=r"^[A-Z0-9]{12}$")
    exclusion_status: Literal["active"]
    effective_on: date
    valid_until: date


@dataclass(frozen=True)
class VerifiedExclusion:
    record: ExclusionRow
    evidence: tuple[Evidence, ...]
    source_id: str = _SAM_EXCLUSIONS


def _exclusion_evidence(ctx: RunContext, row: ExclusionRow) -> tuple[Evidence, ...]:
    fields = {
        "uei": row.uei,
        "exclusion_status": row.exclusion_status,
        "effective_on": row.effective_on.isoformat(),
        "valid_until": row.valid_until.isoformat(),
        "snapshot_id": row.snapshot_id,
        "record_ref": row.record_ref,
    }
    evidence = [
        Evidence(
            evidence_id=ids.evidence_id([_SAM_EXCLUSIONS, row.content_hash, field, value]),
            tier=EvidenceTier.REGISTRY,
            side=EvidenceSide.REGISTRY,
            document_id=None,
            document_version_hash=None,
            locator=None,
            content_hash=row.content_hash,
            quote=value,
            verified=False,
            verifier_log={"field": field},
        )
        for field, value in fields.items()
    ]
    if any(not ctx.verifier.verify(item).verified for item in evidence):
        return ()
    return tuple(item.model_copy(update={"verified": True}) for item in evidence)


async def exact_exclusions(
    ctx: RunContext, checks: RegistryChecks, vendor: VendorRef, as_of: date
) -> tuple[VerifiedExclusion, ...]:
    snapshot = ctx.request.snapshot_id
    uei = vendor.identifiers.uei
    if (
        checks.mode != "snapshot"
        or not snapshot
        or not uei
        or _SAM_EXCLUSIONS not in checks.enabled
        or _SAM_EXCLUSIONS not in ctx.registries.sources()
    ):
        return ()
    rows = await ctx.registries.query(_SAM_EXCLUSIONS, {"snapshot_id": snapshot, "uei": uei})
    matches: dict[str, VerifiedExclusion] = {}
    for raw in rows:
        try:
            row = ExclusionRow.model_validate(raw)
        except ValidationError:
            continue
        if row.snapshot_id != snapshot or row.uei != uei:
            continue
        if not row.effective_on <= as_of <= row.valid_until:
            continue
        evidence = _exclusion_evidence(ctx, row)
        if evidence:
            matches.setdefault(row.record_ref, VerifiedExclusion(row, evidence))
    return tuple(matches.values())
