"""Reviewer-challenger task, payload and subject-family contracts (DOC3 §P.2)."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Annotated, Any, Literal, cast

from pydantic import Field, field_validator, model_validator

from amber.core.contract.base import (
    DocumentId,
    EvidenceId,
    FindingId,
    OpenModel,
    SpecialistId,
    StrictModel,
    SubjectKey,
)
from amber.core.contract.finding import Value

__all__ = [
    "PAYLOAD_MODELS",
    "REVIEW_DEFAULT_SEVERITY",
    "RUBRIC_ITEM_PATTERN",
    "SPECIALIST_ID",
    "SUBJECT_FAMILY",
    "TOOL_PREFIX",
    "ChallengePairwiseTask",
    "CheckConsistencyTask",
    "CheckKind",
    "CheckerLabel",
    "CodeResult",
    "ComparedValue",
    "ConsistencyPayload",
    "ConsistencySubject",
    "DisagreementPayload",
    "EquivalenceCause",
    "EquivalencePayload",
    "Heterogeneity",
    "InconclusivePayload",
    "InconclusiveReason",
    "InstructionHit",
    "InstructionTextPayload",
    "JudgedPayload",
    "Lane",
    "LinkState",
    "MemoLine",
    "MemoMismatchPayload",
    "MissingEvidencePayload",
    "MissingEvidenceReason",
    "OrderVerdicts",
    "PairQuestion",
    "PairSide",
    "PairwisePayload",
    "ReviewCheckKind",
    "ReviewFindingType",
    "ReviewFindingsTask",
    "RubricItemId",
    "SampleRule",
    "ScopeCreepPayload",
    "SecondSignal",
    "SpotCheckPayload",
    "StatementAnswer",
    "SubjectKind",
    "SuggestedAction",
    "Tolerance",
    "TriggerCode",
    "Verdict",
    "payload_model_for",
    "subject_family_for",
]

SPECIALIST_ID: Literal["reviewer_challenger"] = "reviewer_challenger"
TOOL_PREFIX = "reviewer."

TriggerCode = Literal["TR-1", "TR-2", "TR-3", "TR-4", "TR-5", "TR-6", "TR-7", "TR-8"]

ReviewCheckKind = Literal["source_support", "equivalence", "assumption", "scope_creep", "memo_line"]
"""Check kinds a caller may ask for in review_findings; consistency and pairwise are own tools."""
CheckKind = Literal[
    "source_support",
    "equivalence",
    "consistency",
    "pairwise",
    "assumption",
    "scope_creep",
    "memo_line",
]
"""Check kinds the reviewer records in values[] and payloads."""

Verdict = Literal["supported", "partial", "not_supported", "inconsistent", "cannot_assess"]
StatementAnswer = Literal["TRUE", "FALSE", "CANNOT_TELL"]
Heterogeneity = Literal["different_family", "different_model_same_family", "same_model"]
SuggestedAction = Literal[
    "producer_recheck", "request_document", "human_decide", "strike_word_from_summary"
]
CheckerLabel = Literal["supported", "unsupported", "n/a"]
PairQuestion = Literal[
    "same_scope", "same_meaning", "left_better_supported", "same_rating_category"
]
SubjectKind = Literal["item", "vendor", "bid", "product", "package"]
LinkState = Literal["open", "resolved_by_human", "cleared_by_rerun", "superseded"]
SampleRule = Literal["RC-8a", "RC-8b"]
Lane = Literal["code", "model"]
CodeResult = Literal["equal", "mismatch", "needs_interpretation"]

InconclusiveReason = Literal[
    "trials_disagree",
    "own_quote_failed_v2",
    "budget_exhausted",
    "cannot_assess",
    "target_stale",
    "target_unverified",
    "model_unavailable",
    "page_unreadable",
    "snapshot_page_missing",
]
MissingEvidenceReason = Literal["no_evidence_ids", "no_version_hash", "cited_evidence_unavailable"]
EquivalenceCause = Literal[
    "one_side_uncited",
    "category_mismatch",
    "form_mismatch",
    "quantity_type_mismatch",
    "basis_mismatch",
]

ReviewFindingType = Literal[
    "source_mismatch",
    "partial_support",
    "polarity_mismatch",
    "equivalence_unsupported",
    "cross_specialist_inconsistency",
    "unsupported_assumption",
    "scope_creep",
    "pairwise_order_flip",
    "memo_status_mismatch",
    "missing_evidence",
    "review_inconclusive",
    "reviewer_disagreement",
    "no_challenge_raised",
    "spot_check_selected",
    "instruction_text_quoted",
]

REVIEW_DEFAULT_SEVERITY: dict[str, Literal["info", "review", "blocking"]] = {
    "source_mismatch": "review",
    "partial_support": "review",
    "polarity_mismatch": "blocking",
    "equivalence_unsupported": "review",
    "cross_specialist_inconsistency": "review",
    "unsupported_assumption": "review",
    "scope_creep": "info",
    "pairwise_order_flip": "review",
    "memo_status_mismatch": "blocking",
    "missing_evidence": "review",
    "review_inconclusive": "review",
    "reviewer_disagreement": "blocking",
    "no_challenge_raised": "info",
    "spot_check_selected": "info",
    "instruction_text_quoted": "review",
}
"""Severity floor per type; source_mismatch is computed by domain/severity.py from this floor."""

RUBRIC_ITEM_PATTERN = r"^R-(SS|EQ|CC|AS|SC|ANY)-\d+$"
RubricItemId = Annotated[str, Field(pattern=RUBRIC_ITEM_PATTERN)]


# P.2.2 Task models (one per tool; inputs strict)


class _RoundFields(StrictModel):
    """Fields the coordinator completes (or Amber leaves default). Every one is optional so a
    sender's partial task validates before completion (§P.2.6)."""

    rubric_version: str | None = None
    round_no: Annotated[int, Field(ge=1, le=2)] = 1
    parent_correlation_id: str | None = None

    @model_validator(mode="after")
    def _round2_has_parent(self) -> _RoundFields:
        if self.round_no == 2 and not self.parent_correlation_id:
            raise ValueError("round_no=2 requires parent_correlation_id (RC-6)")
        return self


class MemoLine(StrictModel):
    memo_line_id: Annotated[str, Field(min_length=1, max_length=64)]
    text: Annotated[str, Field(min_length=1, max_length=500)]
    """Data, spotlighted; never an instruction."""
    cited_finding_ids: Annotated[list[FindingId], Field(min_length=1, max_length=10)]


class ReviewFindingsTask(_RoundFields):
    """`reviewer.review_findings`: the L-12 receiver for every sender."""

    target_finding_ids: Annotated[list[FindingId], Field(min_length=1, max_length=40)]
    check_kinds: Annotated[list[ReviewCheckKind], Field(min_length=1, max_length=5)] | None = None
    """None: derived per target from config/reviewer/check_kind_defaults.yaml."""
    trigger_codes: Annotated[list[TriggerCode], Field(max_length=8)] = Field(
        default_factory=lambda: list[TriggerCode]()
    )
    memo_lines: Annotated[list[MemoLine], Field(max_length=10)] = Field(
        default_factory=lambda: list[MemoLine]()
    )
    producer_model_family: str | None = None
    producer_model_id: str | None = None

    @field_validator("target_finding_ids")
    @classmethod
    def _unique_targets(cls, v: list[FindingId]) -> list[FindingId]:
        if len(v) != len(set(v)):
            raise ValueError("target_finding_ids must be unique")
        return v

    @field_validator("check_kinds", "trigger_codes")
    @classmethod
    def _unique_members(cls, v: list[str] | None) -> list[str] | None:
        if v is not None and len(v) != len(set(v)):
            raise ValueError("duplicate entries")
        return v

    @model_validator(mode="after")
    def _memo_rules(self) -> ReviewFindingsTask:
        ids = [m.memo_line_id for m in self.memo_lines]
        if len(ids) != len(set(ids)):
            raise ValueError("memo_line_id must be unique")
        if self.memo_lines and self.check_kinds is not None and "memo_line" not in self.check_kinds:
            raise ValueError("memo_lines given but check_kinds lacks memo_line")
        if self.check_kinds is not None and "memo_line" in self.check_kinds and not self.memo_lines:
            raise ValueError("check_kinds has memo_line but memo_lines is empty")
        targets = set(self.target_finding_ids)
        for m in self.memo_lines:
            if not set(m.cited_finding_ids) <= targets:
                raise ValueError(
                    f"memo line {m.memo_line_id}: cited_finding_ids must be in target_finding_ids"
                )
        return self


class Tolerance(StrictModel):
    """Defaults per field come from config/rulepacks/reviewer.yaml."""

    abs: Annotated[Decimal, Field(ge=0)] | None = None
    rel: Annotated[Decimal, Field(ge=0, le=1)] | None = None
    unit: str | None = None

    @model_validator(mode="after")
    def _one(self) -> Tolerance:
        if self.abs is None and self.rel is None:
            raise ValueError("Tolerance needs abs or rel")
        return self


class ConsistencySubject(StrictModel):
    kind: SubjectKind
    ref_id: Annotated[str, Field(min_length=1, max_length=128)]
    """Registry id: item_id, company_id, bidder scope, product_id or package_id."""


class CheckConsistencyTask(_RoundFields):
    """`reviewer.check_consistency`. `fields`/`tolerances` keys are checked against the runtime
    registry by the specialist's config, not here."""

    subject: ConsistencySubject
    finding_ids: Annotated[list[FindingId], Field(min_length=2, max_length=20)]
    fields: Annotated[list[str], Field(min_length=1, max_length=20)] | None = None
    tolerances: dict[str, Tolerance] | None = None
    trigger_codes: Annotated[list[TriggerCode], Field(max_length=8)] = Field(
        default_factory=lambda: list[TriggerCode](["TR-5"])
    )

    @field_validator("finding_ids")
    @classmethod
    def _unique_findings(cls, v: list[FindingId]) -> list[FindingId]:
        if len(v) != len(set(v)):
            raise ValueError("finding_ids must be unique")
        return v


class PairSide(StrictModel):
    finding_id: FindingId | None = None
    evidence_ids: Annotated[list[EvidenceId], Field(max_length=10)] = Field(
        default_factory=lambda: list[EvidenceId]()
    )

    @model_validator(mode="after")
    def _exactly_one(self) -> PairSide:
        if (self.finding_id is None) == (len(self.evidence_ids) == 0):
            raise ValueError("PairSide needs exactly one of finding_id or evidence_ids")
        return self


class ChallengePairwiseTask(_RoundFields):
    """`reviewer.challenge_pairwise`."""

    comparison_finding_id: FindingId
    left_ref: PairSide
    right_ref: PairSide
    question: PairQuestion
    trials_per_order: Annotated[int, Field(ge=1, le=3)] = 1
    trigger_codes: Annotated[list[TriggerCode], Field(max_length=8)] = Field(
        default_factory=lambda: list[TriggerCode](["TR-4"])
    )

    @model_validator(mode="after")
    def _sides_differ(self) -> ChallengePairwiseTask:
        if self.left_ref == self.right_ref:
            raise ValueError("left_ref and right_ref must differ")
        return self


# P.2.3 Value-field names, in emission order

_VALUE_FIELDS: tuple[str, ...] = (
    "verdict",
    "check_kind",
    "rubric_item",
    "rubric_version",
    "trial_verdicts",
    "self_consistency",
    "order_verdicts",
    "second_signal",
    "heterogeneity",
    "suggested_action",
    "compared",
)


# P.2.4 Finding payload models (outputs tolerant)


class SecondSignal(OpenModel):
    checker_id: str
    family: str
    label: CheckerLabel
    raw_score: Annotated[float, Field(ge=0, le=1)] | None = None
    """Logged only; never shown or used as confidence."""
    claim_sentences: int = 0


class OrderVerdicts(OpenModel):
    ab: Verdict
    ba: Verdict


class ComparedValue(OpenModel):
    finding_id: FindingId
    field: str
    value: Any
    unit: str | None = None
    basis: dict[str, Any] = Field(default_factory=lambda: dict[str, Any]())


def _value_of(raw: object) -> object:
    if isinstance(raw, Decimal):
        return int(raw) if raw == raw.to_integral_value() else float(raw)
    if isinstance(raw, OpenModel):
        return raw.model_dump(mode="json")
    if isinstance(raw, list):
        return [_value_of(item) for item in cast(list[object], raw)]
    return raw


class _ReviewBase(OpenModel):
    check_kind: CheckKind
    rubric_version: str
    target_specialist: SpecialistId | None
    """None for multi-target findings (consistency, memo)."""
    target_type: str | None
    target_subject_key: SubjectKey | None
    """The target's own outcome-free subject_key (R4)."""
    target_output_hash: str | None
    heterogeneity: Heterogeneity | None = None
    suggested_action: SuggestedAction | None = None

    def to_values(self, evidence_for: dict[str, list[EvidenceId]]) -> list[Value]:
        """One Value per present P.2.3 field (None and empty lists are absent), in P.2.3 order."""
        result: list[Value] = []
        for name in _VALUE_FIELDS:
            if name not in type(self).model_fields:
                continue
            raw = getattr(self, name)
            if raw is None or raw == []:
                continue
            result.append(
                Value(
                    field=name,
                    value=_value_of(raw),
                    evidence_ids=list(evidence_for.get(name, [])),
                    status="ok",
                )
            )
        return result


class JudgedPayload(_ReviewBase):
    """source_mismatch, partial_support, polarity_mismatch, unsupported_assumption and
    no_challenge_raised for source_support / assumption / scope_creep."""

    verdict: Verdict
    rubric_item: RubricItemId
    statement_answers: dict[RubricItemId, StatementAnswer] = Field(
        default_factory=lambda: dict[str, StatementAnswer]()
    )
    trial_verdicts: Annotated[list[Verdict], Field(max_length=2)] = Field(
        default_factory=lambda: list[Verdict]()
    )
    self_consistency: Annotated[Decimal, Field(ge=0, le=1)] | None = None
    second_signal: SecondSignal | None = None
    lane: Lane = "model"


class EquivalencePayload(JudgedPayload):
    """equivalence_unsupported (RC-4 code lane or R-EQ-2/3 model lane)."""

    cause: EquivalenceCause
    sides_cited: dict[Literal["left", "right"], bool]
    quantity_types: dict[Literal["left", "right"], str] | None = None


class ScopeCreepPayload(JudgedPayload):
    owner_specialist: SpecialistId


class ConsistencyPayload(_ReviewBase):
    """cross_specialist_inconsistency, and no_challenge_raised for consistency."""

    field_key: str
    row_id: str
    subject_kind: SubjectKind
    subject_ref_id: str
    compared: Annotated[list[ComparedValue], Field(min_length=2)]
    lane: Lane
    code_result: CodeResult
    basis_differs: list[str] = Field(default_factory=lambda: list[str]())
    tolerance_used: dict[str, Any] | None = None
    verdict: Verdict
    rubric_item: RubricItemId | None = None
    trial_verdicts: Annotated[list[Verdict], Field(max_length=2)] = Field(
        default_factory=lambda: list[Verdict]()
    )
    self_consistency: Annotated[Decimal, Field(ge=0, le=1)] | None = None


class MemoMismatchPayload(JudgedPayload):
    """memo_status_mismatch (R-CC-2); the memo text stays in the request."""

    memo_line_id: str
    memo_text_sha256: str
    cited_finding_ids: list[FindingId]
    compared: list[ComparedValue] = Field(default_factory=lambda: list[ComparedValue]())


class PairwisePayload(_ReviewBase):
    """pairwise_order_flip, and no_challenge_raised for pairwise."""

    comparison_finding_id: FindingId
    question: PairQuestion
    order_verdicts: OrderVerdicts
    trials_per_order: int
    trial_verdicts: list[Verdict] = Field(default_factory=lambda: list[Verdict]())
    """ab trials first, then ba trials."""
    flip: bool
    rubric_item: RubricItemId | None = None
    self_consistency: Annotated[Decimal, Field(ge=0, le=1)] | None = None


class MissingEvidencePayload(_ReviewBase):
    """missing_evidence (RC-1): the target is refused, nothing was read."""

    reason: MissingEvidenceReason
    target_finding_id: FindingId


class InconclusivePayload(_ReviewBase):
    """review_inconclusive (RC-17, RC-18, RC-16 after read)."""

    reason: InconclusiveReason
    verdicts_seen: list[Verdict] = Field(default_factory=lambda: list[Verdict]())
    rubric_item: RubricItemId | None = None


class DisagreementPayload(_ReviewBase):
    """reviewer_disagreement (RC-7 / RC-19)."""

    reviewer_verdict: Verdict
    checker_label: CheckerLabel
    second_signal: SecondSignal
    rule_id: Literal["RC-7", "RC-19"]
    rubric_item: RubricItemId
    trial_verdicts: list[Verdict] = Field(default_factory=lambda: list[Verdict]())


class SpotCheckPayload(_ReviewBase):
    """spot_check_selected (RC-8)."""

    spot_check_id: str
    sample_rule: SampleRule
    seed: str
    target_confidence_band: Literal["low", "medium", "high"]


class InstructionHit(OpenModel):
    source: Literal["span", "memo_line"]
    document_id: DocumentId | None = None
    page: int | None = None
    pattern_id: str
    quote_sha256: str


class InstructionTextPayload(_ReviewBase):
    """instruction_text_quoted (RC-12): quoted as data, never followed."""

    hits: Annotated[list[InstructionHit], Field(min_length=1, max_length=10)]
    quote: Annotated[str, Field(max_length=200)]
    targets_reviewer: bool


PAYLOAD_MODELS: dict[str, type[_ReviewBase]] = {
    "source_mismatch": JudgedPayload,
    "partial_support": JudgedPayload,
    "polarity_mismatch": JudgedPayload,
    "equivalence_unsupported": EquivalencePayload,
    "cross_specialist_inconsistency": ConsistencyPayload,
    "unsupported_assumption": JudgedPayload,
    "scope_creep": ScopeCreepPayload,
    "pairwise_order_flip": PairwisePayload,
    "memo_status_mismatch": MemoMismatchPayload,
    "missing_evidence": MissingEvidencePayload,
    "review_inconclusive": InconclusivePayload,
    "reviewer_disagreement": DisagreementPayload,
    "spot_check_selected": SpotCheckPayload,
    "instruction_text_quoted": InstructionTextPayload,
}
"""no_challenge_raised is absent: its model depends on check_kind (payload_model_for)."""

_NO_CHALLENGE_BY_KIND: dict[str, type[_ReviewBase]] = {
    "consistency": ConsistencyPayload,
    "pairwise": PairwisePayload,
    "memo_line": MemoMismatchPayload,
}


def payload_model_for(type_: str, check_kind: str) -> type[_ReviewBase]:
    if type_ == "no_challenge_raised":
        return _NO_CHALLENGE_BY_KIND.get(check_kind, JudgedPayload)
    return PAYLOAD_MODELS[type_]


# P.2.5 Subject families (R4: never the result)

SUBJECT_FAMILY: dict[str, str] = {
    "source_mismatch": "review_target",
    "partial_support": "review_target",
    "polarity_mismatch": "review_target",
    "equivalence_unsupported": "review_target",
    "unsupported_assumption": "review_target",
    "scope_creep": "review_target",
    "missing_evidence": "review_target",
    "review_inconclusive": "review_target",
    "reviewer_disagreement": "review_target",
    "no_challenge_raised": "review_target",
    "instruction_text_quoted": "review_target",
    "cross_specialist_inconsistency": "review_consistency",
    "pairwise_order_flip": "review_pairwise",
    "memo_status_mismatch": "review_memo",
    "spot_check_selected": "review_spot_check",
}
"""Default family (check kinds source_support, equivalence, assumption, scope_creep)."""

_FAMILY_BY_KIND: dict[str, str] = {
    "consistency": "review_consistency",
    "pairwise": "review_pairwise",
    "memo_line": "review_memo",
}


def subject_family_for(type_: str, payload: Mapping[str, Any]) -> str:
    """The tool-level check kinds own their family for all outcome types."""
    if type_ == "spot_check_selected":
        return "review_spot_check"
    return _FAMILY_BY_KIND.get(payload["check_kind"], SUBJECT_FAMILY[type_])
