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
    Verdict,
)

__all__ = [
    "EvidenceView",
    "Extracted",
    "PairResult",
    "ReviewLinkRow",
    "RunState",
    "TargetView",
]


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


class TargetView(_Frozen):
    """The allow-listed view of a producer finding.

    Differs from §P.3.1 where the locked `ctx.findings` (a bare `Finding`) cannot fill a field:
    `specialist_id` is resolved by `reader.py` from the wire type and may be None, `scope_id` is
    None (not exposed), and `evidence` stays empty (no evidence read port); `evidence_ids` are kept.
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


@dataclass
class RunState:
    """`pre_core` result of a code-only run; `post_core` moves it into the CoreOutcome."""

    views: dict[str, TargetView] = field(default_factory=lambda: dict[str, TargetView]())
    findings: list[Finding] = field(default_factory=lambda: list[Finding]())
    evidence: dict[str, Evidence] = field(default_factory=lambda: dict[str, Evidence]())
    open_items: list[OpenItem] = field(default_factory=lambda: list[OpenItem]())
    checks_run: list[CheckRun] = field(default_factory=lambda: list[CheckRun]())
    errors: list[ErrorItem] = field(default_factory=lambda: list[ErrorItem]())
    fired: set[str] = field(default_factory=lambda: set[str]())
    """Rule ids that changed an outcome (Review.reason_codes)."""
    config_deps: list[DependsOn] = field(default_factory=lambda: list[DependsOn]())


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
