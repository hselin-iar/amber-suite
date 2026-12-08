"""Request and Envelope with their pieces (DOC3-overall §3.13 L-6, L-7). LOCKED."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import Field, ModelWrapValidatorHandler, model_validator

from amber.core.contract.base import (
    DocumentId,
    EvidenceId,
    FindingId,
    Mode,
    OpenModel,
    ResultId,
    SpecialistId,
    Status,
    StrictModel,
    TaskSize,
)
from amber.core.contract.evidence import Evidence
from amber.core.contract.finding import Finding
from amber.core.contract.registries import (
    HandoffReasonCode,
    TolerantErrorCode,
    TolerantOpenItemReason,
    collect_unknown_enums,
)

__all__ = [
    "UNKNOWN_ENUM_CHECK_ID",
    "Access",
    "Assumption",
    "CheckRun",
    "DependsOn",
    "Envelope",
    "ErrorItem",
    "HandoffRequest",
    "ModelRuntime",
    "OpenItem",
    "Options",
    "Request",
    "Review",
    "RunInfo",
    "SpecialistRef",
]

UNKNOWN_ENUM_CHECK_ID = "CONTRACT_UNKNOWN_ENUM"
"""`checks_run` id of the warning added when an output registry value is unknown (§3.2)."""


# --- L-6 Envelope pieces ----------------------------------------------------------------------


class Access(StrictModel):
    """Set by the coordinator ONLY (CR-bid_leveling-01)."""

    roles: list[str]
    price_view: bool


class OpenItem(OpenModel):
    open_item_id: str
    reason_code: TolerantOpenItemReason
    needed: str
    from_role: str
    question: str
    answer_schema: dict[str, Any]
    blocking: bool
    deadline: date | None
    finding_ids: list[FindingId]
    owner_role: str


class HandoffCitation(StrictModel):
    document_id: DocumentId
    page: int = Field(ge=1)
    evidence_id: EvidenceId


class HandoffFact(StrictModel):
    name: str
    value: str
    evidence_id: EvidenceId


class HandoffContext(StrictModel):
    question: str
    requirements: list[str] = Field(default_factory=list[str])
    citations: list[HandoffCitation] = Field(default_factory=list[HandoffCitation])
    finding_ids: list[FindingId] = Field(default_factory=list[FindingId])
    result_ids: list[ResultId] = Field(default_factory=list[ResultId])
    evidence_gaps: list[str] = Field(default_factory=list[str])
    facts: list[HandoffFact] = Field(default_factory=list[HandoffFact])


class HandoffRequest(OpenModel):
    target_specialist: SpecialistId
    tool: str
    """"prefix.verb_object"."""
    task: dict[str, Any]
    reason_code: HandoffReasonCode
    finding_ids: list[FindingId]
    mode: Literal["same_run", "follow_up"] = "same_run"
    context: HandoffContext | None = Field(default=None, exclude_if=lambda value: value is None)


class Assumption(OpenModel):
    statement: str
    impact: str
    editable_by_human: bool
    finding_ids: list[FindingId]


class CheckRun(OpenModel):
    check_id: str
    result: Literal["pass", "fail", "skipped"]
    location: str | None
    message: str


class DependsOn(OpenModel):
    ref_id: str
    kind: Literal["document", "finding", "result", "snapshot", "decision", "config"]
    """`config` per ruling R3."""
    version: str | None
    content_hash: str


class Review(OpenModel):
    status: Literal["NOT_REQUIRED", "REQUIRED", "PENDING", "DECIDED"]
    reviewer_role: str | None
    reason_codes: list[str] = []  # noqa: RUF012 (pydantic copies defaults)
    decision_ref: str | None = None


class ErrorItem(OpenModel):
    code: TolerantErrorCode
    message: str
    field: str | None = None
    retryable: bool


class ModelRuntime(OpenModel):
    location: Literal["LOCAL", "CLOUD"]
    provider: str
    model: str
    version: str | None


class RunInfo(OpenModel):
    run_id: str
    prompt_version: str
    rule_pack_version: str
    egress_log_ref: str | None
    mode: Literal["agentic", "pipeline"]
    budget_used: dict[str, Any]
    duration_ms: int
    cost_estimate: Decimal | None
    profile_hash: str
    weights_sha256: str | None
    capability_downgrade: bool
    reviewer_same_family: bool


# --- L-7 Request and Envelope -----------------------------------------------------------------


class Options(StrictModel):
    """{response_format concise|detailed, max_findings, cursor, size_hint} (§2.5)."""

    response_format: Literal["concise", "detailed"] = "concise"
    max_findings: int | None = None
    cursor: str | None = None
    size_hint: TaskSize | None = None


class Request(StrictModel):
    schema_version: str
    request_id: str
    correlation_id: str
    caller: str
    project_id: str
    package_id: str | None
    item_ids: list[str] = []  # noqa: RUF012 (pydantic copies defaults)
    document_ids: list[DocumentId] = []  # noqa: RUF012 (pydantic copies defaults)
    jurisdiction_profile_id: str
    deployment_profile_id: str
    mode: Mode = "OFFLINE_SNAPSHOT"
    snapshot_id: str | None = None
    task: dict[str, Any]
    """Validated against ToolEntry.task_model."""
    options: Options = Options()
    access: Access | None = None
    """IGNORED from callers; overwritten by the coordinator."""


class SpecialistRef(OpenModel):
    """Envelope `specialist` {id, version} (§2.5)."""

    id: SpecialistId
    version: str


class Envelope(OpenModel):
    schema_version: str
    request_id: str
    correlation_id: str
    result_id: ResultId
    specialist: SpecialistRef
    model_runtime: ModelRuntime | None
    status: Status
    summary: str
    findings: list[Finding]
    evidence: list[Evidence]
    open_items: list[OpenItem]
    handoff_requests: list[HandoffRequest]
    assumptions: list[Assumption]
    checks_run: list[CheckRun]
    depends_on: list[DependsOn]
    as_of: date | None
    valid_until: date | None
    created_at: datetime
    review: Review
    errors: list[ErrorItem]
    run: RunInfo
    next_cursor: str | None = None

    @model_validator(mode="wrap")
    @classmethod
    def _warn_unknown_enums(
        cls, data: Any, handler: ModelWrapValidatorHandler[Envelope]
    ) -> Envelope:
        """Unknown registry values were mapped to "other"; record each as a checks_run warning."""
        with collect_unknown_enums() as unknown:
            envelope = handler(data)
        for registry, raw in dict.fromkeys(unknown):
            warning = CheckRun(
                check_id=UNKNOWN_ENUM_CHECK_ID,
                result="fail",
                location=registry,
                message=f"warning: unknown {registry} value {raw!r} mapped to 'other'",
            )
            if warning not in envelope.checks_run:
                envelope.checks_run.append(warning)
        return envelope
