"""Scoped document access for the pre-qualification pipeline."""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, ValidationError

from amber.core.contract import (
    DataClass,
    Evidence,
    EvidenceSide,
    EvidenceTier,
    OpenModel,
    StrictModel,
    ids,
)
from amber.core.contract.tasks.prequal import RegistryChecks, VendorRef
from amber.core.domain import name_match
from amber.core.llm import LlmError, ModelUnavailable, to_local_safe
from amber.core.specialist import RunContext
from amber.core.store import ScopeViolation
from amber.core.tools import Tool, ToolSet, shared_toolset
from amber.specialists.prequal.adapters.sam_exclusions import (
    SAM_EXCLUSIONS,
    ExclusionCoverage,
    ExclusionRow,
)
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
    allowed_scopes = ctx.scope_ids or frozenset({ctx.store.write_scope})
    results: list[PrepassResult] = []
    for document_id in dict.fromkeys(document_ids):
        document = ctx.docs.document(document_id)
        if document.scope_id not in allowed_scopes:
            raise ScopeViolation(
                "Assessment documents must belong to an authorized assessment scope"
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
    claims = tuple(item for item in observed_terms if item.issue != "claims_made_trigger")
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
    prompt_ver = "pq_coverage_local_v1" if _is_private(ctx) else "pq_coverage_v1"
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
            prompt_version=prompt_ver,
            temperature=0,
        )
    except ModelUnavailable:
        raise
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


@dataclass(frozen=True)
class VerifiedExclusionCoverage:
    record: ExclusionCoverage
    evidence: tuple[Evidence, ...]


@dataclass(frozen=True)
class VerifiedExclusion:
    record: ExclusionRow
    evidence: tuple[Evidence, ...]
    source_id: str = SAM_EXCLUSIONS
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
            evidence_id=ids.evidence_id([SAM_EXCLUSIONS, content_hash, field, value]),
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
        or SAM_EXCLUSIONS not in checks.enabled
        or SAM_EXCLUSIONS not in ctx.registries.sources()
    ):
        return (), None
    rows = await ctx.registries.query(SAM_EXCLUSIONS, {"snapshot_id": snapshot, "uei": uei})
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
    if set(checks.enabled) == {SAM_EXCLUSIONS} and len(rows) == 1:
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
        or SAM_EXCLUSIONS not in checks.enabled
        or SAM_EXCLUSIONS not in ctx.registries.sources()
    ):
        return (), False
    rows = await ctx.registries.query(
        SAM_EXCLUSIONS, {"snapshot_id": snapshot, "name": vendor.legal_name}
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


def _is_private(ctx: RunContext) -> bool:
    return ctx.profile.location_policy == "LOCAL_ONLY" or ctx.profile.kind == "private"


class _PqToolResult(OpenModel):
    status: str = "ok"


class _CriteriaSetArgs(StrictModel):
    criteria_set_id: str


class _GetCriteriaSetTool(Tool[_CriteriaSetArgs, _PqToolResult]):
    name = "get_criteria_set"
    description = "Read frozen package qualification criteria (thresholds are read-only)."
    args_model = _CriteriaSetArgs
    result_model = _PqToolResult

    async def run(self, args: _CriteriaSetArgs, ctx: RunContext) -> _PqToolResult:
        del args, ctx
        return _PqToolResult()


class _RegistryLookupArgs(StrictModel):
    source_id: str
    identifier: str = ""
    name: str = ""


class _RegistryLookupTool(Tool[_RegistryLookupArgs, _PqToolResult]):
    name = "registry_lookup"
    description = "Query active exclusion or licensing registry snapshot rows."
    args_model = _RegistryLookupArgs
    result_model = _PqToolResult

    async def run(self, args: _RegistryLookupArgs, ctx: RunContext) -> _PqToolResult:
        del args, ctx
        return _PqToolResult()


def _empty_claims() -> list[dict[str, object]]:
    return []


class _UnionClaimArgs(StrictModel):
    claims: list[dict[str, object]] = Field(default_factory=_empty_claims)


class _RecordClaimTool(Tool[_UnionClaimArgs, _PqToolResult]):
    name = "record_claim"
    description = "Record one discriminated claim with verified evidence."
    args_model = _UnionClaimArgs
    result_model = _PqToolResult

    async def run(self, args: _UnionClaimArgs, ctx: RunContext) -> _PqToolResult:
        del args, ctx
        return _PqToolResult()


class _DocClassArgs(StrictModel):
    document_id: str
    doc_class: str
    evidence_ids: list[str] = Field(default_factory=list)


class _FieldValueArgs(StrictModel):
    document_id: str
    field: str
    value_text: str
    unit: str = ""
    evidence_ids: list[str] = Field(default_factory=list)


class _SupersessionArgs(StrictModel):
    newer_document_id: str
    older_document_id: str
    evidence_ids: list[str] = Field(default_factory=list)


class _CoverageTermArgs(StrictModel):
    issue: str
    policy_line: str
    evidence_ids: list[str] = Field(default_factory=list)


class _AdverseItemArgs(StrictModel):
    item_kind: str
    item_date_text: str = ""
    evidence_ids: list[str] = Field(default_factory=list)


class _ExperienceArgs(StrictModel):
    project_label: str
    value_text: str = ""
    similar_mission_critical: bool = False
    year_text: str = ""
    evidence_ids: list[str] = Field(default_factory=list)


class _FinancialNoteArgs(StrictModel):
    statement_type: str
    evidence_ids: list[str] = Field(default_factory=list)


class _PolicyLineMappingArgs(StrictModel):
    template: str = ""
    parameter: str = ""
    operator: str = ""
    threshold_text: str = ""
    hard_hint: bool = False
    evidence_ids: list[str] = Field(default_factory=list)


class _InsufficientArgs(StrictModel):
    field: str
    reason: str
    document_id: str = ""


class _CoiFlatSchema(StrictModel):
    insured_name: str
    policy_expiration: str
    policy_line: str
    limit_text: str = ""
    additional_insured: str = ""
    evidence_id: str


class _SuretyFlatSchema(StrictModel):
    contractor_name: str
    issuer_role: str
    issue_date: str
    single_limit_text: str = ""
    aggregate_limit_text: str = ""
    evidence_id: str


class _EmrFlatSchema(StrictModel):
    contractor_name: str
    factor_text: str
    effective_date: str
    issuer_name: str = ""
    evidence_id: str


class _OshaFlatSchema(StrictModel):
    employer_name: str
    year_text: str
    hours_worked_text: str = ""
    case_count_text: str = ""
    evidence_id: str


class _LicenceFlatSchema(StrictModel):
    licensee_name: str
    licence_class: str
    jurisdiction: str
    expiration_date: str
    evidence_id: str


class _QuestionnaireFlatSchema(StrictModel):
    entity_name: str
    project_label: str = ""
    disclosure_text: str = ""
    evidence_id: str


LOCAL_SCHEMA_DIR = Path(__file__).resolve().parents[4] / "schemas" / "local"


def flat_schemas() -> dict[str, dict[str, Any]]:
    """Local-safe per-form and per-kind JSON schemas for prequal (DOC3 §P.4)."""
    models: dict[str, type[StrictModel]] = {
        "prequal_coi_liability_cert": _CoiFlatSchema,
        "prequal_osha_300a": _OshaFlatSchema,
        "prequal_emr_worksheet": _EmrFlatSchema,
        "prequal_emr_letter": _EmrFlatSchema,
        "prequal_surety_letter": _SuretyFlatSchema,
        "prequal_licence_record": _LicenceFlatSchema,
        "prequal_questionnaire": _QuestionnaireFlatSchema,
        "prequal_coverage_term": _CoverageTermArgs,
        "prequal_policy_line_mapping": _PolicyLineMappingArgs,
    }
    return {name: to_local_safe(model.model_json_schema()) for name, model in models.items()}


def _render_schema(schema: Mapping[str, Any]) -> str:
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def write_local_schemas(out_dir: Path = LOCAL_SCHEMA_DIR, *, check: bool = False) -> list[Path]:
    """Write (or compare when ``check=True``) local-safe schemas; return stale paths."""
    stale: list[Path] = []
    for name, schema in sorted(flat_schemas().items()):
        path = out_dir / f"{name}.json"
        text = _render_schema(schema)
        if path.exists() and path.read_text(encoding="utf-8") == text:
            continue
        stale.append(path)
        if not check:
            out_dir.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
    return stale


def _flat_claim_tool(tool_name: str, desc: str, schema: type[StrictModel]) -> Tool[Any, Any]:
    class _FlatTool(Tool[schema, _PqToolResult]):  # type: ignore[valid-type]
        name = tool_name
        description = desc
        args_model = schema
        result_model = _PqToolResult

        async def run(self, args: Any, ctx: RunContext) -> _PqToolResult:
            del args, ctx
            return _PqToolResult()

    return _FlatTool()


def build_toolset(ctx: RunContext) -> ToolSet:
    """Replace discriminated record_claim with flat per-kind tools in private mode (§P.3.7)."""
    shared = shared_toolset()
    tools: list[Tool[Any, Any]] = [
        *(shared[name] for name in shared),
        _GetCriteriaSetTool(),
        _RegistryLookupTool(),
    ]
    if _is_private(ctx):
        tools.extend(
            [
                _flat_claim_tool("record_doc_class", "Record document class claim.", _DocClassArgs),
                _flat_claim_tool(
                    "record_field_value", "Record field value claim.", _FieldValueArgs
                ),
                _flat_claim_tool(
                    "record_supersession", "Record supersession claim.", _SupersessionArgs
                ),
                _flat_claim_tool(
                    "record_coverage_term", "Record coverage term claim.", _CoverageTermArgs
                ),
                _flat_claim_tool(
                    "record_adverse_item", "Record adverse item claim.", _AdverseItemArgs
                ),
                _flat_claim_tool(
                    "record_experience", "Record project experience claim.", _ExperienceArgs
                ),
                _flat_claim_tool(
                    "record_financial_note", "Record financial note claim.", _FinancialNoteArgs
                ),
                _flat_claim_tool(
                    "record_policy_line_mapping",
                    "Record policy line mapping claim.",
                    _PolicyLineMappingArgs,
                ),
                _flat_claim_tool(
                    "record_insufficient", "Record insufficient evidence.", _InsufficientArgs
                ),
            ]
        )
    else:
        tools.append(_RecordClaimTool())
    return ToolSet.of(*tools)
