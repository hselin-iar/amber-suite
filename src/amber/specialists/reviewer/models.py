"""Internal (non-contract) types (DOC3-reviewer_challenger §P.3.1); never serialised to the wire."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import ConfigDict, Field

from amber.core.contract.base import (
    DocumentId,
    EvidenceId,
    FindingId,
    Severity,
    SpecialistId,
    StrictModel,
    SubjectKey,
)
from amber.core.contract.envelope import CheckRun, DependsOn, ErrorItem, OpenItem
from amber.core.contract.evidence import Evidence, Locator
from amber.core.contract.finding import Finding, Value
from amber.core.contract.tasks.reviewer import (
    CheckKind,
    CodeResult,
    Heterogeneity,
    LinkState,
    PairQuestion,
    RubricItemId,
    StatementAnswer,
    Verdict,
)
from amber.specialists.reviewer.rubric import Rubric

__all__ = [
    "EvidenceView",
    "Extracted",
    "ItemOrder",
    "ItemSession",
    "PairResult",
    "ReviewItem",
    "ReviewLinkRow",
    "RunState",
    "Span",
    "Submitted",
    "TargetView",
]

ItemOrder = Literal["ab", "ba", "single"]


class _Frozen(StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class EvidenceView(_Frozen):
    """One cited evidence of a target (READ_FIELDS evidence group)."""

    evidence_id: EvidenceId
    tier: str
    side: str
    verified: bool
    document_id: DocumentId | None
    document_version_hash: str | None
    locator: Locator | None
    quote: str
    url: str | None = None
    content_hash: str
    normalized: dict[str, Any] | None = None
    data_class: str | None = None


class TargetView(_Frozen):
    """The allow-listed view of a producer finding.

    Differs from §P.3.1 where the locked `ctx.findings` (a bare `Finding`) cannot fill a field:
    `specialist_id` is resolved by `reader.py` from the wire type and may be None, and `scope_id`
    is None (not exposed). `evidence` is read through `ctx.findings.evidence` when the reader has
    it (`evidence_read`); `evidence_ids` are kept either way.
    """

    finding_id: FindingId
    subject_key: SubjectKey
    specialist_id: SpecialistId | None
    type: str
    """Bare type (producer prefix removed)."""
    scope_id: str | None = None
    statement: str
    severity: Severity
    values: list[Value] = Field(default_factory=lambda: list[Value]())
    payload: dict[str, Any] = Field(default_factory=lambda: dict[str, Any]())
    confidence_kind: Literal["extraction", "match", "judgment"]
    confidence_band: Literal["low", "medium", "high"]
    confidence_method: str
    reviewer_role: str | None = None
    freshness: Literal["fresh", "stale", "superseded"] = "fresh"
    dispute_state: Literal["none", "disputed", "resolved"] = "none"
    output_hash: str
    evidence_ids: list[EvidenceId] = Field(default_factory=lambda: list[EvidenceId]())
    evidence: list[EvidenceView] = Field(default_factory=lambda: list[EvidenceView]())
    evidence_read: bool = False
    """True when `ctx.findings` offered the evidence port (RC-1 version and RC-16 checks ran)."""


class Extracted(_Frozen):
    """One side of a consistency pair, as the registry paths read it."""

    finding_id: FindingId
    field: str
    values: list[Any]
    unit: str | None = None
    basis: dict[str, list[Any]] = Field(default_factory=lambda: dict[str, list[Any]]())


class PairResult(_Frozen):
    """`compare_pair` output (§P.3.3)."""

    code_result: CodeResult
    basis_differs: list[str] = Field(default_factory=lambda: list[str]())
    tolerance_used: dict[str, Any] | None = None
    compared: tuple[Extracted, Extracted]
    reason: str


class Span(_Frozen):
    """What the model sees: located text only, spotlighted by `domain/spans.datamark` (§P.3.1)."""

    evidence_id: EvidenceId
    document_id: DocumentId
    document_version_hash: str
    page: int
    bbox: tuple[float, float, float, float] | None = None
    table_id: str | None = None
    quote: str
    source: str = ""
    """Whose document the quote is from, in code's words (never document text)."""
    table_header: list[str] | None = None
    finding_id: FindingId
    """The finding that cites it (a pair or consistency item holds two findings' spans)."""
    side: Literal["left", "right", "single"] = "single"


class ReviewItem(_Frozen):
    """The unit of work: one (target, kind), one memo line, one consistency pair or one pairwise
    order and trial (§P.3.1). `lane="code"` items never reach the model."""

    item_id: str
    check_kind: CheckKind
    targets: list[TargetView]
    spans: list[Span] = Field(default_factory=lambda: list[Span]())
    scope_ids: frozenset[str] = frozenset()
    lane: Literal["code", "model"] = "model"
    order: ItemOrder = "single"
    trial_no: int = 1
    memo_line_id: str | None = None
    memo_text: str | None = None
    row_key: str | None = None
    """Consistency: the registry row key (`<row_id>:<field_key>`)."""
    question: PairQuestion | None = None
    base_payload: dict[str, Any] = Field(default_factory=lambda: dict[str, Any]())
    """Payload fields known before the model answers (consistency row, memo ids, pair ids)."""
    window: int = 0
    """Pages either side of a cited page that `read_page` may open (rule pack `page_window`)."""
    span_tokens: int | None = None
    """Private profile: the span budget per trial (tokens, estimated as chars/4) that the brief
    and `read_page` text are trimmed to; None = no trim (cloud)."""

    @property
    def target_ids(self) -> list[str]:
        return [t.finding_id for t in self.targets]


class Submitted(_Frozen):
    """A `submit_verdict` the code mapped (the model answers statements; code maps, §S.3)."""

    item_id: str
    answers: dict[RubricItemId, StatementAnswer]
    verdict: Verdict
    rubric_item: RubricItemId
    evidence_ids: list[EvidenceId]
    rationale: str
    lane: Literal["agentic", "pipeline"]
    tokens: int = 0


@dataclass
class ItemSession:
    """Mutable per-item tool state (one unit writes it; post_core reads it)."""

    item: ReviewItem
    minted: dict[str, Evidence] = field(default_factory=lambda: dict[str, Evidence]())
    """Evidence this item's `quote_span` minted and verified (V1-V2), by id."""
    minted_for: dict[str, str] = field(default_factory=lambda: dict[str, str]())
    """Producer span evidence id -> the reviewer's own evidence id for the same quote."""
    v2_failures: int = 0
    incompatible: bool = False
    """A `convert_units` call answered INCOMPATIBLE_QUANTITY (R-EQ-3 maps to not_supported)."""
    submitted: Submitted | None = None
    refusals: int = 0
    """Tool calls refused as out of the item (OUT_OF_ITEM_SCOPE / page window)."""
    second_wanted: bool = False
    """RC-17: the first verdict is negative or the target blocking, so trial 2 decides release."""
    second_verdict: str | None = None
    second_answers: dict[str, str] = field(default_factory=lambda: dict[str, str]())
    second_cut: bool = False
    """The item's budget had no tool call left for the second trial."""
    span_left: int | None = None
    """Private: span tokens left in this trial for the brief and `read_page` (None = the trial has
    not drawn yet; `tools.start_trial` resets it)."""
    brief_spans: list[Span] | None = None
    """Private: the spans this trial's brief shows (drawn from the budget once per trial)."""
    unavailable: bool = False
    """RC-18: the item's unit ended on MODEL_UNAVAILABLE before it submitted."""
    second_unavailable: bool = False
    """RC-18: the second trial's call ended on MODEL_UNAVAILABLE."""
    signal: Any = None
    """`checker.CheckerRun` of the second signal (RC-19/RC-20), when the checker was consulted."""
    signal_skip: str | None = None


@dataclass
class RunState:
    """`pre_core` result; units add `submitted` verdicts; `post_core` builds the findings."""

    views: dict[str, TargetView] = field(default_factory=lambda: dict[str, TargetView]())
    findings: list[Finding] = field(default_factory=lambda: list[Finding]())
    evidence: dict[str, Evidence] = field(default_factory=lambda: dict[str, Evidence]())
    open_items: list[OpenItem] = field(default_factory=lambda: list[OpenItem]())
    checks_run: list[CheckRun] = field(default_factory=lambda: list[CheckRun]())
    errors: list[ErrorItem] = field(default_factory=lambda: list[ErrorItem]())
    fired: set[str] = field(default_factory=lambda: set[str]())
    """Rule ids that changed an outcome (Review.reason_codes)."""
    config_deps: list[DependsOn] = field(default_factory=lambda: list[DependsOn]())
    # --- model lane (10b) ---------------------------------------------------------------------
    tool: str = ""
    rubric: Rubric | None = None
    rubric_version: str = ""
    heterogeneity: Heterogeneity = "same_model"
    items: dict[str, ReviewItem] = field(default_factory=lambda: dict[str, ReviewItem]())
    """Model items by item_id = CoreUnit.unit_id (code-lane items are decided in pre_core)."""
    sessions: dict[str, ItemSession] = field(default_factory=lambda: dict[str, ItemSession]())
    unit_of_budget: dict[int, str] = field(default_factory=lambda: dict[int, str]())
    """id(CoreUnit.sub_budget) -> item_id: the locked `toolset(ctx)` sees only the unit's ctx."""
    budget_of_unit: dict[str, Any] = field(default_factory=lambda: dict[str, Any]())
    """Item id -> trial 1's `BudgetHandle` (`tools_per_trial` x targets; its tokens, cost and
    time left are the second trial's)."""
    reserve_of_unit: dict[str, int] = field(default_factory=lambda: dict[str, int]())
    """Item id -> tool calls held back for the RC-17 second trial (trial 1 cannot spend them)."""
    factory: Any = None
    """The run's `FindingFactory` (uniqueness spans pre_core and post_core findings)."""
    reviewed: int = 0
    format_failed: set[str] = field(default_factory=lambda: set[str]())
    """Items whose answer failed the flat schema after the gateway's repair (FORMAT_FAILED)."""
    # --- RC-14 review cache -------------------------------------------------------------------
    cache_keys: dict[str, str] = field(default_factory=lambda: dict[str, str]())
    """Model item id -> the key its link is saved under (single-target `review_findings` items
    only): the RC-14 cache key after a clean miss, else a key the cache never serves."""
    review_repo: Any = None
    """The run's `ReviewerRepo`, when `ctx.store` offers one (None: the cache is off)."""
    round_no: int = 1
    parent_correlation_id: str | None = None


class ReviewLinkRow(StrictModel):
    review_finding_id: str
    target_finding_id: str
    result_id: str
    target_subject_key: str
    target_output_hash: str
    check_kind: CheckKind
    verdict: Verdict
    rubric_version: str
    heterogeneity: Heterogeneity | None
    """None on the code lane (no reviewer model, §P.2.4)."""
    round_no: int
    correlation_id: str
    parent_correlation_id: str | None = None
    cache_key: str
    # Read-side only: the coordinator owns these. `save_review` refuses anything but a new open row.
    state: LinkState = "open"
    decision_ref: str | None = None
