from __future__ import annotations

from decimal import Decimal
from typing import Any, Literal

from pydantic import Field

from amber.core.contract import StrictModel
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
    tool: str
    task: dict[str, Any]
    requirement_set_id: str | None = None
    requirements: dict[str, RequirementRecord] = Field(default_factory=dict)
    claims: dict[str, ClaimRecord] = Field(default_factory=dict)
    declarations: dict[str, DeclarationDraft] = Field(default_factory=dict)
    visited_articles: set[str] = Field(default_factory=set)
    skipped_articles: dict[str, str] = Field(default_factory=dict)
    hidden_hits: list[dict[str, Any]] = Field(default_factory=list[dict[str, Any]])
    injection_hits: list[dict[str, Any]] = Field(default_factory=list[dict[str, Any]])
    unchecked_requirement_ids: set[str] = Field(default_factory=set)


class RuleContext(StrictModel):
    jurisdiction: dict[str, Any] = Field(default_factory=dict)
    rulepack: dict[str, Any] = Field(default_factory=dict)
    dictionary: dict[str, Any] = Field(default_factory=dict)
    allowlists: dict[str, Any] = Field(default_factory=dict)
    access: dict[str, Any] = Field(default_factory=dict)
    size: str = "small"
    follow_up_parent: str | None = None
