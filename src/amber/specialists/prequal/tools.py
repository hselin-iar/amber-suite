"""Scoped document access for the pre-qualification pipeline."""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import Field, ValidationError

from amber.core.contract import DataClass, Evidence, EvidenceSide, EvidenceTier, StrictModel, ids
from amber.core.contract.tasks.prequal import RegistryChecks, VendorRef
from amber.core.domain import name_match
from amber.core.llm import LlmError
from amber.core.specialist import RunContext
from amber.core.store import ScopeViolation
from amber.specialists.prequal.facts_builder import CoverageCandidate, coverage_candidates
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


class CoverageTermClaim(StrictModel):
    kind: Literal["coverage_term"]
    issue: Literal["claims_made_trigger"]
    policy_line: str
    evidence_ids: list[str] = Field(min_length=1)


class CoverageResponse(StrictModel):
    claims: list[CoverageTermClaim]


@dataclass(frozen=True)
class CoverageReview:
    supported: tuple[CoverageCandidate, ...] = ()
    unverified: bool = False


async def review_coverage(
    ctx: RunContext, vendor: VendorRef, prepass: PrepassResult
) -> CoverageReview:
    observed_terms = coverage_candidates(ctx, vendor, prepass)
    claims = tuple(item for item in observed_terms if item.issue == "per_project_aggregate_claimed")
    candidates = tuple(item for item in observed_terms if item.issue == "claims_made_trigger")
    if not candidates:
        return CoverageReview(claims)
    if ctx.budget.exhausted:
        return CoverageReview(claims, unverified=True)
    sample = [
        {
            "policy_line": item.policy_line,
            "term": item.trigger.quote,
            "evidence_id": item.trigger.evidence_id,
        }
        for item in candidates
    ]
    try:
        result = await ctx.llm.chat(
            "mid",
            [
                {
                    "role": "system",
                    "content": (
                        "Report only explicit claims-made coverage terms. Copy each supporting "
                        "evidence ID and its policy line. Do not decide coverage requirements."
                    ),
                },
                {"role": "user", "content": json.dumps(sample, ensure_ascii=True)},
            ],
            response_schema=CoverageResponse,
            ctx=ctx,
            purpose="prequal.record_coverage_term",
            prompt_version="pq_coverage_v1",
            temperature=0,
        )
    except LlmError:
        return CoverageReview(claims, unverified=True)
    ctx.budget.charge(tokens=result.tokens_in + result.tokens_out)
    try:
        response = CoverageResponse.model_validate(result.parsed)
    except ValidationError:
        return CoverageReview(claims, unverified=True)

    observed = {(item.policy_line, item.trigger.evidence_id): item for item in candidates}
    cited: set[tuple[str, str]] = set()
    rejected = False
    for claim in response.claims:
        keys = {(claim.policy_line, evidence_id) for evidence_id in claim.evidence_ids}
        if keys <= observed.keys():
            cited.update(keys)
        else:
            rejected = True
    valid = tuple(item for key, item in observed.items() if key in cited)
    return CoverageReview((*valid, *claims), unverified=rejected or cited != observed.keys())


_SAM_EXCLUSIONS = "sam_exclusions"


class ExclusionRow(StrictModel):
    snapshot_id: str = Field(min_length=1)
    record_ref: str = Field(min_length=1)
    content_hash: str = Field(min_length=1)
    uei: str = Field(pattern=r"^[A-Z0-9]{12}$")
    legal_name: str | None = None
    exclusion_status: Literal["active"]
    effective_on: date
    valid_until: date


class ExclusionCoverage(StrictModel):
    snapshot_id: str = Field(min_length=1)
    registry_source_id: Literal["sam_exclusions"]
    content_hash: str = Field(min_length=1)
    uei: str = Field(pattern=r"^[A-Z0-9]{12}$")
    query_basis: Literal["identifier"]
    outcome: Literal["no_match"]
    coverage_note: str = Field(min_length=1, max_length=200)
    effective_on: date
    valid_until: date


@dataclass(frozen=True)
class VerifiedExclusionCoverage:
    record: ExclusionCoverage
    evidence: tuple[Evidence, ...]


@dataclass(frozen=True)
class VerifiedExclusion:
    record: ExclusionRow
    evidence: tuple[Evidence, ...]
    source_id: str = _SAM_EXCLUSIONS
    name_score: Decimal | None = None


def _exclusion_evidence(
    ctx: RunContext, row: ExclusionRow, *, name: str | None = None
) -> tuple[Evidence, ...]:
    fields = {
        "uei": row.uei,
        "exclusion_status": row.exclusion_status,
        "effective_on": row.effective_on.isoformat(),
        "valid_until": row.valid_until.isoformat(),
        "snapshot_id": row.snapshot_id,
        "record_ref": row.record_ref,
    }
    if name:
        fields["legal_name"] = name
    return _verified_registry_fields(ctx, row.content_hash, fields)


def _verified_registry_fields(
    ctx: RunContext, content_hash: str, fields: Mapping[str, str]
) -> tuple[Evidence, ...]:
    evidence = [
        Evidence(
            evidence_id=ids.evidence_id([_SAM_EXCLUSIONS, content_hash, field, value]),
            tier=EvidenceTier.REGISTRY,
            side=EvidenceSide.REGISTRY,
            document_id=None,
            document_version_hash=None,
            locator=None,
            content_hash=content_hash,
            quote=value,
            verified=False,
            verifier_log={"field": field},
        )
        for field, value in fields.items()
    ]
    if any(not ctx.verifier.verify(item).verified for item in evidence):
        return ()
    return tuple(item.model_copy(update={"verified": True}) for item in evidence)


def _verified_coverage(
    ctx: RunContext, raw: Mapping[str, object], snapshot: str, uei: str, as_of: date
) -> VerifiedExclusionCoverage | None:
    try:
        record = ExclusionCoverage.model_validate(raw)
    except ValidationError:
        return None
    if (
        record.snapshot_id != snapshot
        or record.uei != uei
        or not record.effective_on <= as_of <= record.valid_until
    ):
        return None
    evidence = _verified_registry_fields(
        ctx,
        record.content_hash,
        {
            "snapshot_id": record.snapshot_id,
            "registry_source_id": record.registry_source_id,
            "uei": record.uei,
            "query_basis": record.query_basis,
            "outcome": record.outcome,
            "coverage_note": record.coverage_note,
            "effective_on": record.effective_on.isoformat(),
            "valid_until": record.valid_until.isoformat(),
        },
    )
    return VerifiedExclusionCoverage(record, evidence) if evidence else None


async def exact_exclusions(
    ctx: RunContext, checks: RegistryChecks, vendor: VendorRef, as_of: date
) -> tuple[tuple[VerifiedExclusion, ...], VerifiedExclusionCoverage | None]:
    snapshot = ctx.request.snapshot_id
    uei = vendor.identifiers.uei
    if (
        checks.mode != "snapshot"
        or not snapshot
        or not uei
        or _SAM_EXCLUSIONS not in checks.enabled
        or _SAM_EXCLUSIONS not in ctx.registries.sources()
    ):
        return (), None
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
    # An identifier query can return one coverage record in place of matching rows.
    # A missing response or a mixture with ordinary rows cannot establish absence.
    coverage = None
    if set(checks.enabled) == {_SAM_EXCLUSIONS} and len(rows) == 1:
        coverage = _verified_coverage(ctx, rows[0], snapshot, uei, as_of)
    return tuple(matches.values()), coverage


async def possible_exclusions(
    ctx: RunContext,
    checks: RegistryChecks,
    vendor: VendorRef,
    as_of: date,
    minimum: Decimal,
) -> tuple[tuple[VerifiedExclusion, ...], bool]:
    snapshot = ctx.request.snapshot_id
    if (
        checks.mode != "snapshot"
        or not snapshot
        or not vendor.legal_name
        or _SAM_EXCLUSIONS not in checks.enabled
        or _SAM_EXCLUSIONS not in ctx.registries.sources()
    ):
        return (), False
    rows = await ctx.registries.query(
        _SAM_EXCLUSIONS, {"snapshot_id": snapshot, "name": vendor.legal_name}
    )
    matches: dict[str, VerifiedExclusion] = {}
    for raw in rows:
        try:
            row = ExclusionRow.model_validate(raw)
        except ValidationError:
            continue
        if (
            row.snapshot_id != snapshot
            or not row.legal_name
            or row.uei == vendor.identifiers.uei
            or not row.effective_on <= as_of <= row.valid_until
        ):
            continue
        score = name_match(vendor.legal_name, row.legal_name).score
        if score < minimum:
            continue
        evidence = _exclusion_evidence(ctx, row, name=row.legal_name)
        if evidence:
            matches.setdefault(row.record_ref, VerifiedExclusion(row, evidence, name_score=score))
    return tuple(matches.values()), not rows
