from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Any, Literal, cast

from pydantic import ConfigDict, Field

from amber.core.contract import EquipmentClass, StrictModel
from amber.core.contract.registries import ErrorCode
from amber.core.contract.tasks.compliance import (
    Condition,
    ExtractionRoute,
    MappingBasis,
    Obligation,
    Operator,
    Qualifier,
    RequiredValue,
    RequirementStatus,
    SourceKind,
    SupplierDocType,
    Verdict,
)
from amber.core.errors import register as register_error


class RequirementDraft(StrictModel):
    source_kind: SourceKind
    section: str
    article: str
    span_evidence_id: str
    parent_evidence_id: str | None = None
    term: str
    parameter: str
    operator: Operator
    value: RequiredValue
    unit: str | None
    condition: Condition = Condition()
    obligation_word: Literal["shall", "must", "minimum", "maximum", "should", "may", "none"]
    applies_to: list[str] = Field(default_factory=list)
    edition_printed: str | None = None


class RequirementRecord(StrictModel):
    requirement_id: str
    requirement_set_id: str
    draft: RequirementDraft
    obligation: Obligation
    safety_class: bool
    must_check: bool
    status: RequirementStatus
    canonical_unit: str | None
    normalized_value: Decimal | None
    precedence_rule: str | None = None
    addendum_ref: str | None = None


class Identity(StrictModel):
    maker: str | None
    model: str | None
    options: list[str] = Field(default_factory=list)
    serial: str | None = None


class ClaimDraft(StrictModel):
    document_id: str
    evidence_id: str
    document_type: SupplierDocType
    identity: Identity
    parameter: str
    value: RequiredValue
    unit: str | None
    condition: Condition = Condition()
    qualifier: Qualifier = "unstated"
    column_header: str | None = None
    is_assertion_only: bool = False


class ClaimRecord(StrictModel):
    claim_id: str
    draft: ClaimDraft
    evidence_rank: int
    evidence_tier: str
    admissible: bool
    inadmissible_reason: str | None
    extraction_route: ExtractionRoute
    agreement: Decimal
    normalized_value: Decimal | None
    canonical_unit: str | None
    unverified: bool


class DeclarationDraft(StrictModel):
    document_id: str
    evidence_id: str
    requirement_ids: list[str]
    mapping_basis: MappingBasis


class AddendumOp(StrictModel):
    op: Literal["modify", "delete", "add"]
    addendum_document_id: str
    evidence_id: str
    target_requirement_id: str | None = None
    new_draft: RequirementDraft | None = None


class Comparison(StrictModel):
    computation_id: str
    satisfied: bool | None
    margin: Decimal | None
    normalized_required: Decimal | None
    normalized_offered: Decimal | None
    reason: str


class VerdictResult(StrictModel):
    pair_key: str
    requirement_id: str
    verdict: Verdict
    governing_claim_id: str | None
    other_claim_ids: list[str]
    comparison: Comparison | None
    declared_ref: str | None
    depends_on_judgment: bool
    fired_rules: list[str]


class FindingDraft(StrictModel):
    type: str
    payload: dict[str, Any]
    severity: Literal["info", "review", "blocking"]
    evidence_ids: list[str] = Field(default_factory=list)
    statement_template_id: str


class OpenItemDraft(StrictModel):
    reason_code: str
    needed: str
    from_role: str
    question: str
    answer_schema: dict[str, Any]
    blocking: bool
    finding_ids: list[str] = Field(default_factory=list)
    owner_role: str


class CheckRun(StrictModel):
    check_id: str
    result: Literal["pass", "fail", "skipped"]
    location: str | None
    message: str


class RuleEffect(StrictModel):
    rule_id: str
    finding_drafts: list[FindingDraft] = Field(default_factory=list[FindingDraft])
    open_items: list[OpenItemDraft] = Field(default_factory=list[OpenItemDraft])
    verdict_overrides: dict[str, Verdict] = Field(default_factory=dict)
    severity_overrides: dict[str, Literal["info", "review", "blocking"]] = Field(
        default_factory=dict
    )
    status_floor: str | None = None
    checks: list[CheckRun] = Field(default_factory=list[CheckRun])


class RunState(StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=False)

    tool: str
    task: dict[str, Any]
    requirement_set_id: str | None = None
    equipment_class: EquipmentClass | None = None
    item_id: str | None = None
    needs_build: bool = True
    rebuilt_from_stale: bool = False
    persisted_requirement_set_scope: str | None = None
    stored_req_set_result_id: str | None = None
    stored_req_findings: dict[str, tuple[str, str]] = Field(default_factory=dict)
    decisions_read: dict[str, tuple[str, str]] = Field(default_factory=dict)
    source_doc_hashes: dict[str, str] = Field(default_factory=dict)
    doc_routes: dict[str, str] = Field(default_factory=dict)
    doc_types: dict[str, str] = Field(default_factory=dict)
    precedence_rule: str | None = None
    precedence_hash: str = ""
    dictionary_version: str = ""
    dictionary_hash: str = ""
    rule_pack_version: str = ""
    rule_pack_hash: str = ""
    standards_hash: str = ""
    safety_categories_hash: str = ""
    must_check_hash: str = ""
    must_check_parameters: list[str] = Field(default_factory=list)
    requirements: dict[str, RequirementRecord] = Field(default_factory=dict)
    claims: dict[str, ClaimRecord] = Field(default_factory=dict)
    offered_for: dict[str, list[str]] = Field(default_factory=dict)
    """requirement_id -> claim ids quoted for an `unmapped` requirement (never compared)."""
    declarations: dict[str, DeclarationDraft] = Field(default_factory=dict)
    addenda_ops: list[AddendumOp] = Field(default_factory=list[AddendumOp])
    verdicts: dict[str, VerdictResult] = Field(default_factory=dict)
    visited_articles: set[str] = Field(default_factory=set)
    skipped_articles: dict[str, str] = Field(default_factory=dict)
    hidden_hits: list[dict[str, Any]] = Field(default_factory=list[dict[str, Any]])
    injection_hits: list[dict[str, Any]] = Field(default_factory=list[dict[str, Any]])
    unchecked_requirement_ids: set[str] = Field(default_factory=set)
    finding_drafts: list[FindingDraft] = Field(default_factory=list[FindingDraft])
    open_item_drafts: list[OpenItemDraft] = Field(default_factory=list[OpenItemDraft])
    checks: list[CheckRun] = Field(default_factory=list[CheckRun])
    reads: dict[str, list[str]] = Field(default_factory=dict)

    def must_check_without_claim(self) -> bool:
        """Return True if any active must-check requirement currently lacks a claim."""
        claimed_params = {claim.draft.parameter for claim in self.claims.values()}
        return any(
            req.must_check and req.status == "active" and req.draft.parameter not in claimed_params
            for req in self.requirements.values()
        )


class RuleContext(StrictModel):
    jurisdiction: dict[str, Any] = Field(default_factory=dict)
    rulepack: dict[str, Any] = Field(default_factory=dict)
    dictionary: dict[str, Any] = Field(default_factory=dict)
    allowlists: dict[str, Any] = Field(default_factory=dict)
    access: dict[str, Any] = Field(default_factory=dict)
    size: str = "small"
    follow_up_parent: str | None = None


class RequirementSetNotFound(ValueError):
    """Unknown requirement_set_id (§P.6 -> SCHEMA_INVALID)."""

    def __init__(self, requirement_set_id: str) -> None:
        super().__init__(f"unknown requirement_set_id {requirement_set_id!r}")
        self.field = "/task/requirement_set_id"


class CandidateScopeMismatch(PermissionError):
    """Candidate document outside bidder_scope_id (§P.6 -> SCOPE_VIOLATION)."""


class AddendumOrderAmbiguous(ValueError):
    """Multiple addenda without unambiguous issue order (§P.6)."""


class DictionaryInvalid(ValueError):
    """Startup failure when compliance dictionary fails validation (§P.6)."""


class AllowlistInvalid(ValueError):
    """Startup failure when standards allowlist fails validation (§P.6)."""


register_error(RequirementSetNotFound, ErrorCode.SCHEMA_INVALID, False)
register_error(CandidateScopeMismatch, ErrorCode.SCOPE_VIOLATION, False)


def from_local_value(raw: Mapping[str, Any]) -> RequiredValue:
    """Convert local `{value_kind, number, text, lo, hi, items}` into `RequiredValue` (§P.4)."""
    kind = str(raw.get("value_kind") or "")
    if kind == "number":
        num = raw.get("number")
        if num is None:
            raise ValueError("local value_kind='number' requires 'number'")
        return Decimal(str(num))
    if kind == "text":
        txt = raw.get("text")
        if txt is None:
            raise ValueError("local value_kind='text' requires 'text'")
        return str(txt)
    if kind == "range":
        lo = raw.get("lo")
        hi = raw.get("hi")
        if lo is None and hi is None:
            raise ValueError("local value_kind='range' requires 'lo' or 'hi'")
        return [
            Decimal(str(lo)) if lo is not None else Decimal("0"),
            Decimal(str(hi)) if hi is not None else Decimal("0"),
        ]
    if kind == "set":
        raw_items = cast(list[object], raw.get("items") or [])
        return [str(x) for x in raw_items]
    raise ValueError(f"unsupported local value_kind {kind!r}")
