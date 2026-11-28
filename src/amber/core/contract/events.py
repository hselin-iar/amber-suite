"""RunEvent, TraceBlobRef and the event payload models (DOC3-overall §3.13 L-9). LOCKED.

Core kinds and their payload fields are those of DOC2-overall §2.14 and §2.15 C, one class per
kind. Envelope fields (span_id, node_id, edge_id, ...) live on RunEvent, not in payloads.
Domain events are `domain.<specialist_id>.<name>`; a specialist registers SHORT names and the
registry adds the prefix (ruling R10b), so no specialist can register another's namespace.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from amber.core.contract.base import FindingId, OpenModel, SpecialistId, Status
from amber.core.contract.registries import (
    DecisionKind,
    HandoffReasonCode,
    RoleAlias,
    TolerantDataClass,
    TolerantOpenItemReason,
)

__all__ = [
    "CORE_EVENT_PAYLOADS",
    "DOMAIN_EVENT_PAYLOADS",
    "BudgetChangedPayload",
    "BudgetRemaining",
    "ControlAppliedPayload",
    "ControlRejectedPayload",
    "ControlRequestedPayload",
    "DecisionRecordedPayload",
    "DeploymentAuditCompletedPayload",
    "DeploymentPostureCheckedPayload",
    "EgressDecisionPayload",
    "FindingEmittedPayload",
    "FindingRecomputedPayload",
    "FindingStalePayload",
    "GateFiredPayload",
    "HandoffPayload",
    "LlmCallPayload",
    "LlmStartedPayload",
    "OpenItemAnsweredPayload",
    "OpenItemCreatedPayload",
    "OpenItemExpiredPayload",
    "PlanEdge",
    "PlanNode",
    "RevisionDiffedPayload",
    "RunEvent",
    "RunFinishedPayload",
    "RunPausedPayload",
    "RunPlannedPayload",
    "RunResumedPayload",
    "RunStartedPayload",
    "StaleCause",
    "StepFinishedPayload",
    "StepStartedPayload",
    "ToolCallPayload",
    "ToolProgressPayload",
    "ToolStartedPayload",
    "TraceBlobRef",
    "VerifierResultPayload",
    "payload_model_for",
    "register_domain_events",
]


class TraceBlobRef(OpenModel):
    ref: str
    sha256: str
    bytes: int
    data_class: TolerantDataClass


class RunEvent(OpenModel):
    event_id: str
    seq: int
    run_id: str
    request_id: str
    correlation_id: str
    parent_run_id: str | None
    span_id: str
    parent_span_id: str | None
    node_id: str | None
    edge_id: str | None
    specialist: SpecialistId | None
    step_id: str | None
    ts: datetime
    kind: str
    """Core kind (§2.14 + §2.15 C) or "domain.<specialist_id>.<name>" (registered)."""
    payload: dict[str, Any]
    """Validated against the payload model for `kind` when one is known."""
    payload_hash: str
    actor: str
    """"system" | "agent" | "human:<id>"."""
    scope_id: str

    @model_validator(mode="after")
    def _validate_payload(self) -> RunEvent:
        model = payload_model_for(self.kind)
        if model is not None:
            model.model_validate(self.payload)
        return self


# --- run.* ------------------------------------------------------------------------------------


class PlanNode(OpenModel):
    node_id: str
    specialist: SpecialistId
    tool: str
    budget_max: dict[str, Any]
    depends_on: list[str]


class PlanEdge(OpenModel):
    model_config = ConfigDict(extra="ignore", validate_by_name=True, serialize_by_alias=True)

    edge_id: str
    from_: str = Field(alias="from")
    to: str
    kind: Literal["data", "handoff", "follow_up"]


class RunPlannedPayload(OpenModel):
    """Call plan (§2.14); nodes and edges per CR-overall-24."""

    nodes: list[PlanNode]
    edges: list[PlanEdge]
    size: str
    budgets: dict[str, Any]


class RunStartedPayload(OpenModel):
    """CR-overall-31."""

    deployment_profile_id: str
    profile_hash: str
    mode: Literal["agentic", "pipeline"]


class RunFinishedPayload(OpenModel):
    status: Status
    """Terminal status."""


class RunPausedPayload(OpenModel):
    """Coordinator-emitted (CR-overall-29); no payload fields listed."""


class RunResumedPayload(OpenModel):
    """Coordinator-emitted (CR-overall-29); no payload fields listed."""


# --- step.* and budget ------------------------------------------------------------------------


class BudgetRemaining(OpenModel):
    """{tools, tokens, cost} (CR-overall-30)."""

    tools: int
    tokens: int
    cost: Decimal | None


class StepStartedPayload(OpenModel):
    step_name: str
    idempotency_key: str
    attempt: int
    subject_ref: str | None = None
    """BL-06."""


class StepFinishedPayload(OpenModel):
    step_name: str
    idempotency_key: str
    attempt: int
    budget_used: dict[str, Any]
    budget_remaining: BudgetRemaining
    """CR-overall-30."""
    subject_ref: str | None = None
    """BL-06."""


class BudgetChangedPayload(OpenModel):
    """Fires on set_budget (CR-overall-30)."""

    budget_remaining: BudgetRemaining


# --- llm.* and tool.* (two-phase by call_id, CR-overall-28) -------------------------------------


class LlmStartedPayload(OpenModel):
    call_id: str
    role: RoleAlias


class LlmCallPayload(OpenModel):
    call_id: str
    role: RoleAlias
    provider: str
    model_id: str
    location: Literal["LOCAL", "CLOUD"]
    tokens_in: int
    tokens_out: int
    latency_ms: int
    cost_estimate: Decimal | None
    prompt_ref: str
    completion_ref: str | None
    """Text stored in TraceBlob, scope-locked."""
    finish_reason: str | None
    time_to_first_chunk_ms: int | None = None
    prompt_version: str
    response_model: str | None
    error_type: str | None = None


class ToolStartedPayload(OpenModel):
    call_id: str
    tool: str


class ToolCallPayload(OpenModel):
    call_id: str
    tool: str
    args: dict[str, Any]
    """IDs only."""
    result_ref: str | None
    duration_ms: int
    error: str | None = None
    result_summary: str | None = None
    """LT-05."""
    source_id: str | None = None
    """Registry calls (PQ-05)."""
    mode: str | None = None
    """Registry calls (PQ-05)."""
    rate_limit_remaining: int | None = None
    """Registry calls (PQ-05)."""
    terms_decision: Literal["allowed", "transient_only", "denied", "unknown"] | None = None
    """Registry calls (PQ-05)."""


class ToolProgressPayload(OpenModel):
    """SR-06."""

    call_id: str
    done: int
    total: int
    unit: str


# --- verifier, gates, findings ----------------------------------------------------------------


class VerifierResultPayload(OpenModel):
    claim_id: str
    checks: dict[str, Any]
    """V1-V5 pass/fail with reasons."""
    repair_attempt: int
    finding_id: FindingId | None = None
    evidence_id: str | None = None
    requirement_id: str | None = None
    """CO-06."""


class GateFiredPayload(OpenModel):
    rule_id: str
    effect: str
    """Status change, block or needs_human."""
    finding_ids: list[FindingId]
    requirement_id: str | None = None
    """CO-06."""
    vendor_company_id: str | None = None
    """PQ-05."""
    criterion_id: str | None = None
    """PQ-05."""
    checker_id: str | None = None
    """RC-04."""
    checker_label: str | None = None
    """RC-04."""
    reviewer_verdict: str | None = None
    """RC-04."""


class FindingEmittedPayload(OpenModel):
    finding_id: FindingId
    finding_ref: str
    producing_step_ids: list[str]
    evidence_ids: list[str]
    """CR-overall-26."""


class StaleCause(OpenModel):
    kind: str
    ref: str
    version_hash: str


class FindingStalePayload(OpenModel):
    finding_id: FindingId
    freshness_from: Literal["fresh", "stale", "superseded"]
    freshness_to: Literal["fresh", "stale", "superseded"]
    cause: StaleCause
    via: list[str]
    """CR-overall-27."""


class FindingRecomputedPayload(OpenModel):
    finding_id: FindingId
    output_hash_before: str
    output_hash_after: str
    early_cutoff: bool
    """CR-overall-27."""


class RevisionDiffedPayload(OpenModel):
    """CR-overall-27; no payload fields listed."""


# --- handoffs, egress, open items, controls, decisions, deployment ------------------------------


class HandoffPayload(OpenModel):
    """handoff.requested / handoff.scheduled / handoff.denied."""

    target_specialist: SpecialistId
    tool: str
    reason_code: HandoffReasonCode
    mode: Literal["same_run", "follow_up"]


class EgressDecisionPayload(OpenModel):
    """Mirrors the hash-chained EgressLog row (CR-overall-31, PDp-06)."""

    destination_class: str
    decision: str
    rule_id: str
    seq: int
    row_hash: str


class OpenItemCreatedPayload(OpenModel):
    """CR-overall-32."""

    open_item_id: str
    reason_code: TolerantOpenItemReason
    deadline: date | None
    answer_schema: dict[str, Any] | str
    """The schema, or a ref to it."""
    owner_role: str
    blocking: bool
    finding_ids: list[FindingId]


class OpenItemAnsweredPayload(OpenModel):
    open_item_id: str
    decision_id: str


class OpenItemExpiredPayload(OpenModel):
    open_item_id: str


class ControlRequestedPayload(OpenModel):
    """CR-overall-29."""

    command_id: str
    command: str
    args: dict[str, Any] = {}  # noqa: RUF012 (pydantic copies defaults)


class ControlAppliedPayload(OpenModel):
    command_id: str
    command: str


class ControlRejectedPayload(OpenModel):
    command_id: str
    command: str
    reason: str


class DecisionRecordedPayload(OpenModel):
    """Emitted for every HumanDecision (CR-overall-29)."""

    decision_id: str
    kind: DecisionKind


class DeploymentPostureCheckedPayload(OpenModel):
    """PDp-06; fields defined by DOC3-private_deployment (A12)."""


class DeploymentAuditCompletedPayload(OpenModel):
    """PDp-06; fields defined by DOC3-private_deployment (A12)."""


CORE_EVENT_PAYLOADS: Final[Mapping[str, type[BaseModel]]] = {
    "run.planned": RunPlannedPayload,
    "run.started": RunStartedPayload,
    "run.finished": RunFinishedPayload,
    "run.paused": RunPausedPayload,
    "run.resumed": RunResumedPayload,
    "step.started": StepStartedPayload,
    "step.finished": StepFinishedPayload,
    "budget.changed": BudgetChangedPayload,
    "llm.started": LlmStartedPayload,
    "llm.call": LlmCallPayload,
    "tool.started": ToolStartedPayload,
    "tool.call": ToolCallPayload,
    "tool.progress": ToolProgressPayload,
    "verifier.result": VerifierResultPayload,
    "gate.fired": GateFiredPayload,
    "finding.emitted": FindingEmittedPayload,
    "finding.stale": FindingStalePayload,
    "finding.recomputed": FindingRecomputedPayload,
    "revision.diffed": RevisionDiffedPayload,
    "handoff.requested": HandoffPayload,
    "handoff.scheduled": HandoffPayload,
    "handoff.denied": HandoffPayload,
    "egress.decision": EgressDecisionPayload,
    "open_item.created": OpenItemCreatedPayload,
    "open_item.answered": OpenItemAnsweredPayload,
    "open_item.expired": OpenItemExpiredPayload,
    "control.requested": ControlRequestedPayload,
    "control.applied": ControlAppliedPayload,
    "control.rejected": ControlRejectedPayload,
    "decision.recorded": DecisionRecordedPayload,
    "deployment.posture_checked": DeploymentPostureCheckedPayload,
    "deployment.audit_completed": DeploymentAuditCompletedPayload,
}

DOMAIN_EVENT_PAYLOADS: dict[str, type[BaseModel]] = {}
"""Wire kind "domain.<specialist_id>.<name>" -> payload model."""

_SHORT_NAME = re.compile(r"^[a-z][a-z0-9_]*$")


def register_domain_events(
    specialist_id: SpecialistId, events: Mapping[str, type[BaseModel]]
) -> None:
    """Register a specialist's DOMAIN_EVENTS by short name; the prefix is added here (R10b)."""
    for name, model in events.items():
        if not _SHORT_NAME.fullmatch(name):
            raise ValueError(f"domain event key {name!r} must be a short name (R10b)")
        kind = f"domain.{specialist_id}.{name}"
        existing = DOMAIN_EVENT_PAYLOADS.get(kind)
        if existing is not None and existing is not model:
            raise ValueError(f"domain event {kind!r} already registered")
        DOMAIN_EVENT_PAYLOADS[kind] = model


def payload_model_for(kind: str) -> type[BaseModel] | None:
    """The payload model for a wire kind, or None for an unknown (e.g. unregistered) kind."""
    return CORE_EVENT_PAYLOADS.get(kind) or DOMAIN_EVENT_PAYLOADS.get(kind)
