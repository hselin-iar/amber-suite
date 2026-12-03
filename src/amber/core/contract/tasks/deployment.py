"""Private-deployment task, policy, payload and seam contracts (DOC3-private_deployment §P.2).

Inputs are StrictModel, outputs and payloads OpenModel. Shared types come from
`amber.core.contract` and are never redefined: `RoleAlias` and `ErrorCode` are the locked registry
enums (DOC3 restates the same values as Literals). CRs built here, as recorded in docs/adr/0001:
CR-DOC3-private_deployment-02 (`ProfileView` field list; `RunContext.profile` imports it) and
CR-DOC3-private_deployment-03 (`PolicyChangePayload`, registered for `policy_change` at import).

Reconciled with code that existed before this module (each a superset of DOC3, kept as built):
- `ModelEntry` adds `family` (CR-DOC3-reviewer_challenger-01), `basis` and `placeholder`
  (A5, `core/llm/models.py` re-exports it).
- `ProfileView.id` / `.hash` stay plain `str` (A6 shape; DOC3 shows the ProfileId / Sha256
  patterns).
- The eval-harness file seam (§P.2.7) keeps the A9 shape: `EvalRunManifest.models` and
  `.hardware` use `EvalModelEntryView` / `EvalHardwareProfile` (`eval/results.py` re-exports them
  as `ModelEntryView` / `HardwareProfile`), not the §P.2.3/§P.2.4 `ModelEntryView` /
  `HardwareProfile` that findings and parity reports use.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any, Literal, Self

from pydantic import Field, model_validator

from amber.core.contract.base import (
    OpenModel,
    Severity,
    SpecialistId,
    Status,
    StrictModel,
    SubjectKey,
)
from amber.core.contract.decisions import register_decision_payload
from amber.core.contract.registries import DecisionKind, ErrorCode, RoleAlias

__all__ = [
    "DECISION_ERROR_CODE",
    "DEPLOYMENT_DEFAULT_SEVERITY",
    "PAYLOAD_MODELS",
    "PLACEHOLDER_BASIS",
    "PROCESS_METRICS",
    "SPECIALIST_ID",
    "SUBJECT_FAMILY",
    "TOOL_PREFIX",
    "AllowEntry",
    "AllowKind",
    "AnomalyFlagPayload",
    "AuditLogGapPayload",
    "AuditRunTask",
    "BudgetCaps",
    "CallChannel",
    "CallIntent",
    "CallKind",
    "CallerId",
    "CanaryDetectedPayload",
    "CaptureDiscrepancyPayload",
    "CaptureSummary",
    "CaptureTool",
    "CheckProfileTask",
    "Classification",
    "CompareRunsTask",
    "ComparisonKind",
    "Decision",
    "DecisionReason",
    "DeploymentFindingType",
    "DestinationClass",
    "EgressAllowedPayload",
    "EgressBlockedPayload",
    "EgressDecision",
    "EgressManifest",
    "EntryClass",
    "EvalCaseResult",
    "EvalFieldScore",
    "EvalHardwareProfile",
    "EvalItemResult",
    "EvalMode",
    "EvalModelEntryView",
    "EvalRunManifest",
    "FieldScore",
    "HardwareProfile",
    "LatencySample",
    "LatencyScope",
    "Location",
    "ManifestEntry",
    "ManifestUndeclaredCallPayload",
    "ModelEntry",
    "ModelEntryView",
    "ModelRegistryMismatchPayload",
    "ModelSelectionRecord",
    "ModelUnavailableEventPayload",
    "OutputFormat",
    "ParityGapPayload",
    "ParityMetric",
    "ParityMetricPayload",
    "ParityReport",
    "ParityRow",
    "PolicyAnswerCapability",
    "PolicyAnswerClassRow",
    "PolicyAnswerClear",
    "PolicyAnswerEndpoint",
    "PolicyChangePayload",
    "PolicyClass",
    "PostureResultCode",
    "ProfileActivePayload",
    "ProfileId",
    "ProfileInvalidPayload",
    "ProfileKind",
    "ProfileView",
    "RedactionAppliedPayload",
    "RefSha",
    "ReportSide",
    "RunRef",
    "Runtime",
    "RuntimePostureCheckPayload",
    "ScanLocation",
    "SecretPatternDetectedPayload",
    "Sha256",
    "TimeWindow",
    "TraceDataClass",
    "WebMode",
    "subject_family_for",
]

# --- P.2.1 Enums and literals -----------------------------------------------------------------

SPECIALIST_ID: Literal["private_deployment"] = "private_deployment"
TOOL_PREFIX = "deployment."

Sha256 = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
ProfileKind = Literal["cloud", "hybrid", "private"]
ProfileId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{1,31}$")]
""""cloud" | "hybrid" | "private" | "private_native" (M-9)."""
Runtime = Literal["docker_desktop_wsl2", "docker_linux_nvidia_ctk", "native"]
WebMode = Literal["ONLINE", "OFFLINE_SNAPSHOT", "OFFLINE_SNAPSHOT_ONLY"]
Location = Literal["LOCAL", "CLOUD"]
CallKind = Literal["model", "fetch", "search", "registry", "ocr", "socket"]
CallerId = SpecialistId | Literal["coordinator", "eval", "deployment", "ingest"]
"""Manifests exist for all of these."""
CallChannel = Literal["core.llm", "core.fetch", "core.ingest", "guarded_client", "socket_hook"]
DestinationClass = Literal["local", "external"]
EgressDecision = Literal["allow", "redact", "block"]
"""`redact` is legal only in hybrid."""
AllowKind = Literal["model", "fetch", "search", "registry_api", "ocr", "other"]
PolicyClass = Literal["public", "internal", "confidential", "unclassified"]
"""DOC2 "DataClass", renamed: `DataClass` is the locked TraceBlob type."""
EntryClass = Literal["public", "internal", "confidential"]
"""An AllowEntry / manifest ceiling (never "unclassified")."""
TraceDataClass = Literal["public", "internal", "price", "vendor_confidential", "system"]
"""= the locked core `DataClass` values, restated for the policy-class mapping only."""
PostureResultCode = Literal["pass", "fail", "skipped"]
ComparisonKind = Literal[
    "cloud_vs_private", "agentic_vs_pipeline", "prompt_versions", "model_versions"
]
LatencyScope = Literal["per_llm_call", "per_specialist_run", "end_to_end"]
OutputFormat = Literal["json", "md", "both"]
CaptureTool = Literal["tcpdump", "nft_log", "pktmon", "wf_log"]
RefSha = Annotated[str, Field(pattern=r"^(capture:[A-Za-z0-9_-]{1,64}|sha256:[0-9a-f]{64})$")]
"""A capture id or a registered file hash; never a filesystem path from a caller."""


class DecisionReason(StrEnum):
    """`EgressLog.reason_code` and `Decision.reason_code` (closed list)."""

    OK_LOCAL = "OK_LOCAL"
    OK_ALLOWLISTED = "OK_ALLOWLISTED"
    OK_REDACTED = "OK_REDACTED"
    CALLER_UNKNOWN = "CALLER_UNKNOWN"
    PROJECT_MISMATCH = "PROJECT_MISMATCH"
    NO_CALL_CONTEXT = "NO_CALL_CONTEXT"
    NOT_IN_MANIFEST = "NOT_IN_MANIFEST"
    NOT_ON_ALLOWLIST = "NOT_ON_ALLOWLIST"
    ENTRY_EXPIRED = "ENTRY_EXPIRED"
    CLASS_EXCEEDS_ENTRY = "CLASS_EXCEEDS_ENTRY"
    UNCLASSIFIED_FIELD = "UNCLASSIFIED_FIELD"
    NEW_ENDPOINT = "NEW_ENDPOINT"
    MODEL_NOT_REGISTERED = "MODEL_NOT_REGISTERED"
    WEIGHTS_HASH_MISMATCH = "WEIGHTS_HASH_MISMATCH"
    MODEL_UNHEALTHY = "MODEL_UNHEALTHY"
    CONTEXT_LIMIT = "CONTEXT_LIMIT"
    CALLER_RESTRICTED = "CALLER_RESTRICTED"
    SECRET_IN_PAYLOAD = "SECRET_IN_PAYLOAD"
    AUDIT_UNAVAILABLE = "AUDIT_UNAVAILABLE"
    PROFILE_MISMATCH = "PROFILE_MISMATCH"
    UNGUARDED_SOCKET = "UNGUARDED_SOCKET"
    CAPABILITY_NOT_VALIDATED = "CAPABILITY_NOT_VALIDATED"
    WEB_MODE_FORBIDDEN = "WEB_MODE_FORBIDDEN"


DECISION_ERROR_CODE: dict[DecisionReason, ErrorCode | None] = {
    DecisionReason.OK_LOCAL: None,
    DecisionReason.OK_ALLOWLISTED: None,
    DecisionReason.OK_REDACTED: None,
    DecisionReason.CALLER_UNKNOWN: ErrorCode.POLICY_BLOCKED,
    DecisionReason.PROJECT_MISMATCH: ErrorCode.POLICY_BLOCKED,
    DecisionReason.NO_CALL_CONTEXT: ErrorCode.POLICY_BLOCKED,
    DecisionReason.NOT_IN_MANIFEST: ErrorCode.EGRESS_DENIED,
    DecisionReason.NOT_ON_ALLOWLIST: ErrorCode.EGRESS_DENIED,
    DecisionReason.ENTRY_EXPIRED: ErrorCode.EGRESS_DENIED,
    DecisionReason.CLASS_EXCEEDS_ENTRY: ErrorCode.EGRESS_DENIED,
    DecisionReason.UNCLASSIFIED_FIELD: ErrorCode.EGRESS_DENIED,
    DecisionReason.NEW_ENDPOINT: ErrorCode.EGRESS_DENIED,
    DecisionReason.MODEL_NOT_REGISTERED: ErrorCode.POLICY_BLOCKED,
    DecisionReason.WEIGHTS_HASH_MISMATCH: ErrorCode.POLICY_BLOCKED,
    DecisionReason.MODEL_UNHEALTHY: ErrorCode.MODEL_UNAVAILABLE,
    DecisionReason.CONTEXT_LIMIT: ErrorCode.INSUFFICIENT_EVIDENCE,
    DecisionReason.CALLER_RESTRICTED: ErrorCode.POLICY_BLOCKED,
    DecisionReason.SECRET_IN_PAYLOAD: ErrorCode.POLICY_BLOCKED,
    DecisionReason.AUDIT_UNAVAILABLE: ErrorCode.AUDIT_UNAVAILABLE,
    DecisionReason.PROFILE_MISMATCH: ErrorCode.POLICY_BLOCKED,
    DecisionReason.UNGUARDED_SOCKET: ErrorCode.EGRESS_DENIED,
    DecisionReason.CAPABILITY_NOT_VALIDATED: ErrorCode.POLICY_BLOCKED,
    DecisionReason.WEB_MODE_FORBIDDEN: ErrorCode.POLICY_BLOCKED,
}
"""The code the caller puts in `errors[]` (DOC2 §S.7); CONTEXT_LIMIT abstains (PD-17)."""

DeploymentFindingType = Literal[
    "profile_active",
    "profile_invalid",
    "runtime_posture_check",
    "manifest_undeclared_call",
    "egress_blocked",
    "egress_allowed",
    "redaction_applied",
    "model_registry_mismatch",
    "model_unavailable_event",
    "audit_log_gap",
    "canary_detected",
    "secret_pattern_detected",
    "capture_discrepancy",
    "anomaly_flag",
    "parity_metric",
    "parity_gap",
]

DEPLOYMENT_DEFAULT_SEVERITY: dict[str, Severity] = {
    "profile_active": "info",
    "profile_invalid": "blocking",
    "runtime_posture_check": "info",
    "manifest_undeclared_call": "blocking",
    "egress_blocked": "review",
    "egress_allowed": "info",
    "redaction_applied": "info",
    "model_registry_mismatch": "blocking",
    "model_unavailable_event": "review",
    "audit_log_gap": "blocking",
    "canary_detected": "blocking",
    "secret_pattern_detected": "blocking",
    "capture_discrepancy": "blocking",
    "anomaly_flag": "review",
    "parity_metric": "info",
    "parity_gap": "review",
}
"""A failed posture check is blocking (findings.severity_for); parity_gap is blocking on PD-20."""

ParityMetric = Literal[
    "per_field_accuracy",
    "hallucinated_field_rate",
    "per_item_agreement",
    "agreement_2x2",
    "abstention_rate_answerable",
    "abstention_rate_unanswerable",
    "dangerous_error_rate",
    "unsupported_claim_rate",
    "verifier_pass_rate",
    "json_valid_first_try",
    "json_valid_after_repair",
    "wrong_valid_schema_rate",
    "pass3_rate",
    "latency_p50_ms",
    "latency_p95_ms",
    "tokens_per_s",
    "vram_peak_mb",
    "ctx_tokens",
    "tool_calls_per_item",
    "repairs_per_item",
    "budget_tokens_used",
    "cost_estimate_usd",
]
PROCESS_METRICS: frozenset[str] = frozenset(
    {"tool_calls_per_item", "repairs_per_item", "budget_tokens_used", "cost_estimate_usd"}
)
"""Process metrics: agentic_vs_pipeline comparisons only (C18)."""


# --- P.2.2 Task models (one per tool) ---------------------------------------------------------


class RunRef(StrictModel):
    """Exactly one of request_id, correlation_id, eval_run_id."""

    request_id: str | None = None
    correlation_id: str | None = None
    eval_run_id: str | None = None

    @model_validator(mode="after")
    def _one(self) -> Self:
        refs = (self.request_id, self.correlation_id, self.eval_run_id)
        if sum(x is not None for x in refs) != 1:
            raise ValueError("run_ref needs exactly one of request_id, correlation_id, eval_run_id")
        return self


class TimeWindow(StrictModel):
    """ISO-8601 UTC; defaults to the run's own start/end."""

    start: datetime
    end: datetime

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.end <= self.start:
            raise ValueError("end must be after start")
        return self


class CheckProfileTask(StrictModel):
    """deployment.check_profile"""

    profile_id: ProfileId | None = None
    """Default = the active profile; another id is reported only, never activated."""
    include_runtime_checks: bool = True
    specialists: list[SpecialistId] | None = Field(default=None, max_length=9)


class AuditRunTask(StrictModel):
    """deployment.audit_run"""

    run_ref: RunRef
    canary_set_id: str | None = Field(
        default=None, pattern=r"^SYN-CANARY-[0-9A-Za-z_-]{1,32}$|^CANARY-[0-9A-Za-z_-]{1,32}$"
    )
    capture_ref: RefSha | None = None
    time_window: TimeWindow | None = None


class CompareRunsTask(StrictModel):
    """deployment.compare_runs"""

    comparison_kind: ComparisonKind = "cloud_vs_private"
    baseline_eval_run_id: str | None = None
    candidate_eval_run_id: str | None = None
    baseline_run_id: str | None = None
    candidate_run_id: str | None = None
    case_set_hash: Sha256 | None = None
    """Required for the eval-run pair; run pairs use the input fingerprint."""
    specialists: list[SpecialistId] | None = Field(default=None, max_length=9)
    latency_scope: list[LatencyScope] = Field(
        default_factory=lambda: ["per_llm_call", "per_specialist_run", "end_to_end"],
        min_length=1,
    )
    align_on: Literal["subject_key"] = "subject_key"
    """Fixed (CR-overall-33; ruling R4)."""
    bootstrap_resamples: int = Field(default=2000, ge=200, le=20000)
    output_format: OutputFormat = "both"

    @model_validator(mode="after")
    def _pair(self) -> Self:
        eval_pair = self.baseline_eval_run_id is not None and self.candidate_eval_run_id is not None
        run_pair = self.baseline_run_id is not None and self.candidate_run_id is not None
        if eval_pair == run_pair:
            raise ValueError(
                "give exactly one pair: (baseline_eval_run_id, candidate_eval_run_id) "
                "or (baseline_run_id, candidate_run_id)"
            )
        if eval_pair and self.case_set_hash is None:
            raise ValueError("case_set_hash is required for an eval-run pair")
        return self


# --- P.2.3 Policy models ----------------------------------------------------------------------


class AllowEntry(StrictModel):
    """One allowlisted outbound destination (DOC2 §S.6)."""

    entry_id: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{1,63}$")
    kind: AllowKind
    host: str
    """DNS name or literal IP; no wildcards (v1)."""
    port: int = Field(ge=1, le=65535)
    path_prefix: str | None = None
    max_class: EntryClass
    expires_at: datetime | None = None
    decision_ref: str
    """HumanDecision id (kind policy_change); RT-01 resolves it."""


PLACEHOLDER_BASIS = "no_public_default"
"""A `basis` starting with this marks an unsigned placeholder; the gateway never calls it."""


class ModelEntry(StrictModel):
    """Role alias to model binding of a profile (DOC2 §S.6), plus family and basis."""

    alias: RoleAlias
    location: Location
    provider: str = Field(pattern=r"^(byok:[a-z0-9_]{1,32}|llamacpp|ollama|minicheck)$")
    base_url: str
    """BYOK: must match an AllowEntry; LOCAL: http://llm:8080/v1 | http://checker:8081."""
    api_key_env: str | None = None
    """Name of an env var holding the key; never a key (BYOK only)."""
    model_id: str
    family: str | None = None
    """CR-DOC3-reviewer_challenger-01; None = family unknown (the reviewer treats it as same)."""
    file_name: str | None = None
    weights_sha256: Sha256 | None = None
    quant: str | None = None
    ctx_tokens: int = Field(ge=512)
    """Configured context (PD-17 uses this, never the advertised maximum)."""
    server_version: str | None = None
    chat_format: str | None = None
    source_repo: str | None = None
    source_revision: str | None = None
    licence: str
    """RT-11: mandatory; the rejected list is enforced in CI."""
    decision_ref: str
    basis: str = Field(min_length=1)
    """Every config value carries a basis (config/AGENTS.md); see PLACEHOLDER_BASIS."""

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.location == "LOCAL":
            if self.weights_sha256 is None:
                raise ValueError("LOCAL entries need weights_sha256 (PD-14)")
            if self.api_key_env is not None:
                raise ValueError("LOCAL entries carry no api_key_env")
        else:
            if self.api_key_env is None:
                raise ValueError("CLOUD entries need api_key_env (BYOK)")
            if self.weights_sha256 is not None:
                raise ValueError("CLOUD entries carry no weights_sha256")
        return self

    @property
    def placeholder(self) -> bool:
        return self.basis.startswith(PLACEHOLDER_BASIS)


class ManifestEntry(StrictModel):
    """One declared outbound purpose of one caller."""

    kind: Literal["model", "fetch", "search", "registry", "ocr"]
    purpose: str = Field(pattern=r"^[a-z0-9_]+\.[a-z0-9_.]+$")
    """E.g. "llm.chat", "fetch.page", "registry.live_lookup"."""
    destination_ref: str
    """AllowEntry.entry_id | "local:llm" | "local:parser" | "local:checker"."""
    max_class: EntryClass
    fields_sent: list[str] = Field(max_length=200)
    """Field paths; a trailing ".*" allows a subtree."""


class EgressManifest(StrictModel):
    """Declared outbound calls of one caller (DOC2 §S.6; config/egress_manifests/<caller>.yaml)."""

    specialist_id: CallerId
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    entries: list[ManifestEntry]


class BudgetCaps(StrictModel):
    """Per-size caps of a deployment profile."""

    tools: int = Field(ge=1)
    tokens: int = Field(ge=1)
    cost_usd: Decimal | None = Field(default=None, ge=0)
    wall_ms: int = Field(ge=1)


class ProfileView(StrictModel):
    """`ctx.profile`: read-only view of the deployment profile (CR-DOC3-private_deployment-02)."""

    id: str
    hash: str
    kind: ProfileKind
    version: int
    location_policy: Literal["LOCAL_ONLY", "CLOUD_ALLOWED", "HYBRID"]
    """private = LOCAL_ONLY (compliance reads this)."""
    web_mode: WebMode
    max_budgets: dict[Literal["small", "medium", "large"], BudgetCaps]
    handoff_gate: Literal["auto", "operator"]
    max_parallel_units: int = Field(ge=1, le=16)
    """Read by compliance and prequal (R7)."""
    max_context: int | None = None
    """ctx_tokens of the LOCAL llm entry (private); None in cloud (PD-17)."""
    flags: dict[str, bool | int | str] = Field(default_factory=dict[str, bool | int | str])
    """Registered keys: "eval_mode" (bool), "reviewer.enabled" (bool), "tool_calls"."""
    specialists: dict[str, dict[str, bool | int | str]] = Field(
        default_factory=dict[str, dict[str, bool | int | str]]
    )
    """Per-specialist switches, e.g. specialists.schedule_risk.link_mode."""


class HardwareProfile(OpenModel):
    """Host hardware and runtime facts (DOC2 §S.6)."""

    hw_id: str
    os: str
    os_build: str | None = None
    gpu_name: str | None = None
    vram_total_mb: int | None = None
    driver_version: str | None = None
    cuda_version: str | None = None
    cpu: str
    ram_gb: int
    runtime: Runtime
    docker_version: str | None = None
    notes: list[str] = Field(default_factory=list[str])
    """E14: Docker Desktop statistics/update settings acknowledged off."""


class CaptureSummary(OpenModel):
    """Host packet-capture summary (DOC2 §S.6, plus host_background_packets and compose_cidrs)."""

    capture_id: str
    host_os: str
    tool: CaptureTool
    window_start: datetime
    window_end: datetime
    interfaces: list[str]
    filter: str
    compose_cidrs: list[str]
    """Source ranges that count (compose subnets / Docker VM adapter)."""
    non_local_packets: int = Field(ge=0)
    """Destination outside local ranges and source in compose_cidrs."""
    host_background_packets: int = Field(ge=0)
    """Host OS traffic, listed separately; never fails the run (DOC2 §S.11.5)."""
    edge_drop_counter: int | None = None
    file_sha256: Sha256


# --- P.2.4 Finding payload models -------------------------------------------------------------


class _Payload(OpenModel):
    """Every payload carries the run or profile it speaks about."""

    run_key: str | None = None
    """ids.run_key(): "corr:<id>" | "req:<id>" | "eval:<id>"."""
    profile_id: ProfileId | None = None
    profile_hash: Sha256 | None = None


class ModelEntryView(OpenModel):
    """What the console shows of a ModelEntry; no api_key_env, no base_url path."""

    alias: RoleAlias
    location: Location
    provider: str
    model_id: str
    weights_sha256: Sha256 | None = None
    quant: str | None = None
    ctx_tokens_configured: int
    server_version: str | None = None
    chat_format: str | None = None
    licence: str


class ProfileActivePayload(_Payload):
    profile_kind: ProfileKind
    version: int
    web_mode: WebMode
    compose_file: str | None = None
    allowlist_count: int
    allowlist_entries: list[AllowEntry]
    model_registry: list[ModelEntryView]
    class_registry_version: str
    manifest_hashes: dict[str, Sha256]
    """specialist_id -> manifest hash (requested subset)."""
    hardware: HardwareProfile | None = None


class ProfileInvalidPayload(_Payload):
    violation_code: str
    """"INV-1".."INV-8" | "RT-02".. | "PD-14" | "PD-15" | "PD-21" | "SCHEMA"."""
    field_path: str | None = None
    """JSON pointer into the profile file."""
    detail_code: str
    """Enumerated machine code, e.g. "private_allowlist_not_empty"."""


class RuntimePostureCheckPayload(_Payload):
    check_id: str = Field(pattern=r"^RT-(0[1-9]|1[0-2])$")
    result: PostureResultCode
    skipped_reason: (
        Literal[
            "not_private_profile",
            "docker_desktop",
            "native_runtime",
            "tool_absent",
            "no_gpu_expected",
        ]
        | None
    ) = None
    evidence_kind: Literal["system_config", "system_log", "host_capture"]
    observed: dict[str, str | int | bool] = Field(default_factory=dict[str, str | int | bool])
    """Non-secret facts (counts, ports, versions)."""
    fresh_until: datetime | None = None


class ManifestUndeclaredCallPayload(_Payload):
    caller: str
    call_kind: CallKind
    destination: str
    count: int
    first_seq: int
    last_seq: int
    rule_id: Literal["PD-2", "PD-6"]


class EgressBlockedPayload(_Payload):
    caller: str
    call_kind: CallKind
    destination: str
    destination_class: DestinationClass
    calls_blocked: int
    counts_by_rule: dict[str, int]
    counts_by_reason: dict[str, int]
    first_seq: int
    last_seq: int


class EgressAllowedPayload(_Payload):
    """Cloud and hybrid only."""

    caller: str
    call_kind: CallKind
    destination: str
    calls_allowed_external: int
    max_data_class: PolicyClass
    payload_bytes_total: int
    first_seq: int
    last_seq: int


class RedactionAppliedPayload(_Payload):
    """Hybrid only."""

    caller: str
    call_kind: CallKind
    destination: str
    rows: int
    redaction_map_hash: Sha256
    fields_masked: int


class ModelRegistryMismatchPayload(_Payload):
    alias: RoleAlias
    mismatch_kind: Literal[
        "model_id_not_registered",
        "weights_hash_mismatch",
        "location_mismatch",
        "licence_missing",
        "licence_rejected",
        "alias_unresolved",
        "cloud_entry_in_private",
    ]
    model_id: str | None = None
    expected_sha256: Sha256 | None = None
    observed_sha256: Sha256 | None = None


class ModelUnavailableEventPayload(_Payload):
    alias: RoleAlias
    provider: str
    count: int
    first_seq: int
    error_kind: Literal["connect_refused", "timeout", "oom", "http_5xx", "health_failed"]
    external_rows_after: int
    """Must be 0; more raises a blocking audit_log_gap."""


class AuditLogGapPayload(_Payload):
    gap_kind: Literal[
        "missing_seq", "chain_break", "mirror_mismatch", "step_without_row", "row_without_event"
    ]
    first_bad_seq: int | None = None
    rows_checked: int
    log_hash_chain_ok: bool
    step_ref: str | None = None


class ScanLocation(OpenModel):
    location_kind: Literal["envelope", "log", "trace", "run_event", "cache", "prompt"]
    location_ref: str
    """result_id | log seq | blob ref | event id; never content."""
    count: int


class CanaryDetectedPayload(_Payload):
    canary_set_id: str
    canary_id: str
    """The id, never the string."""
    home_scope_id: str
    found_scope_id: str
    locations: list[ScanLocation]


class SecretPatternDetectedPayload(_Payload):
    pattern_id: str
    locations: list[ScanLocation]


class CaptureDiscrepancyPayload(_Payload):
    capture_id: str | None
    discrepancy_kind: Literal[
        "non_local_packets", "unlogged_packets", "window_mismatch", "capture_missing"
    ]
    non_local_packets: int = 0
    unexplained_packets: int = 0


class AnomalyFlagPayload(_Payload):
    caller: str
    anomaly_kind: Literal["rate", "denials", "new_destination"]
    observed: Decimal
    limit: Decimal | None = None
    window_s: int | None = None
    destination: str | None = None


class ParityRow(OpenModel):
    """One parity cell (DOC2 §S.6 ParityRow, plus counts for agreement_2x2)."""

    specialist: SpecialistId
    field_type: str
    """"_all" for specialist-wide metrics."""
    metric: ParityMetric
    baseline_value: Decimal | None
    candidate_value: Decimal | None
    delta: Decimal | None
    delta_ci95: tuple[Decimal, Decimal] | None
    n_items: int
    tolerance: Annotated[Decimal | str, Field(union_mode="left_to_right")] | None
    """A number, or the rule text "candidate<=baseline" (DOC3 §P.2.4). A numeric string is
    read as the number, so a tolerance keeps its Decimal type through JSON."""
    flag: Literal["none", "review", "blocking"]
    counts: dict[str, int] | None = None
    """agreement_2x2: both_right / baseline_only / candidate_only / both_wrong."""
    scope: LatencyScope | None = None
    cold: bool | None = None


class ParityMetricPayload(_Payload):
    case_set_hash: str
    baseline_eval_run_id: str | None
    candidate_eval_run_id: str | None
    row: ParityRow


class ParityGapPayload(ParityMetricPayload):
    gap_kind: Literal[
        "accuracy_below_tolerance",
        "abstention_above_tolerance",
        "dangerous_error_excess",
        "agreement_low",
    ]
    pd20_fired: bool = False


PAYLOAD_MODELS: dict[str, type[_Payload]] = {
    "profile_active": ProfileActivePayload,
    "profile_invalid": ProfileInvalidPayload,
    "runtime_posture_check": RuntimePostureCheckPayload,
    "manifest_undeclared_call": ManifestUndeclaredCallPayload,
    "egress_blocked": EgressBlockedPayload,
    "egress_allowed": EgressAllowedPayload,
    "redaction_applied": RedactionAppliedPayload,
    "model_registry_mismatch": ModelRegistryMismatchPayload,
    "model_unavailable_event": ModelUnavailableEventPayload,
    "audit_log_gap": AuditLogGapPayload,
    "canary_detected": CanaryDetectedPayload,
    "secret_pattern_detected": SecretPatternDetectedPayload,
    "capture_discrepancy": CaptureDiscrepancyPayload,
    "anomaly_flag": AnomalyFlagPayload,
    "parity_metric": ParityMetricPayload,
    "parity_gap": ParityGapPayload,
}


# --- P.2.5 Subject families (R4: never the result) --------------------------------------------

SUBJECT_FAMILY: dict[str, str] = {
    "profile_active": "profile",
    "profile_invalid": "profile_violation",
    "runtime_posture_check": "posture_check",
    "manifest_undeclared_call": "egress_call",
    "egress_blocked": "egress_call",
    "egress_allowed": "egress_call",
    "redaction_applied": "egress_call",
    "model_registry_mismatch": "model_entry",
    "model_unavailable_event": "model_runtime",
    "audit_log_gap": "egress_log",
    "canary_detected": "canary",
    "secret_pattern_detected": "secret_scan",
    "capture_discrepancy": "capture",
    "anomaly_flag": "anomaly",
    "parity_metric": "parity_cell",
    "parity_gap": "parity_cell",
}


def subject_family_for(type_: str, payload: Mapping[str, Any]) -> str:
    """The family depends on the finding type only (§P.2.5)."""
    return SUBJECT_FAMILY[type_]


# --- P.2.6 In-process seam types (egress.check), library level ----------------------------------


class CallIntent(StrictModel):
    """Built by core.llm / core.fetch / GuardedTransport, never by a specialist."""

    run_id: str
    request_id: str
    correlation_id: str
    project_id: str
    scope_id: str
    caller: CallerId
    """The specialist whose run triggered the call (manifest owner)."""
    channel: CallChannel
    call_kind: CallKind
    destination: str = Field(pattern=r"^([A-Za-z0-9.-]+:[0-9]{1,5}|local:[a-z_]+)$")
    """host:port or local:<svc>."""
    path: str | None = Field(default=None, max_length=256)
    """Matched against AllowEntry.path_prefix; logged only as a hash."""
    purpose: str
    field_paths: list[str] = Field(default_factory=list[str], max_length=200)
    """Derived from the typed request model, not from text."""
    doc_types: list[str] = Field(default_factory=list[str], max_length=20)
    payload_hash: Sha256
    payload_bytes: int = Field(ge=0)
    model_id: str | None = None
    role_alias: RoleAlias | None = None
    prompt_tokens_est: int | None = Field(default=None, ge=0)
    max_output_tokens: int | None = Field(default=None, ge=0)
    span_id: str | None = None
    parent_span_id: str | None = None
    node_id: str | None = None


class Decision(OpenModel):
    """The egress gateway's answer to one CallIntent."""

    decision: EgressDecision
    rule_id: str
    """"PD-2", ..., or "ALLOW" for an allow."""
    reason_code: DecisionReason
    seq: int | None = None
    row_hash: str | None = None
    destination_class: DestinationClass
    policy_class: PolicyClass
    redaction_map_hash: Sha256 | None = None
    error_code: ErrorCode | None = None
    """DECISION_ERROR_CODE[reason_code]."""
    profile_hash: Sha256

    @property
    def allowed(self) -> bool:
        return self.decision in ("allow", "redact")


class Classification(OpenModel):
    """classify.py output."""

    data_class: TraceDataClass
    """Locked TraceBlob class of the whole payload (max over fields)."""
    policy_class: PolicyClass
    """unclassified is treated as confidential by PD-3."""
    unclassified_paths: list[str] = Field(default_factory=list[str])


class ModelSelectionRecord(StrictModel):
    """DOC2 §S.11.3 step 5."""

    candidate_id: str
    alias_scope: list[RoleAlias]
    model_id: str
    weights_sha256: Sha256
    source_repo: str
    source_revision: str
    quant: str
    server_version: str
    protocol_hash: Sha256
    smoke_report_sha256: Sha256
    variant: Literal["one_step", "two_step"]
    hw_id: str


class PolicyChangePayload(StrictModel):
    """HumanDecision payload for kind policy_change (CR-DOC3-private_deployment-03)."""

    change_kind: Literal[
        "approve_endpoint",
        "add_class_row",
        "approve_model",
        "clear_security_event",
        "switch_profile",
        "approve_profile",
        "record_model_selection",
        "set_private_capability",
    ]
    subject_id: str
    """entry_id | field_path | alias | security event id | profile id."""
    approve: bool
    reason: str = Field(min_length=1, max_length=500)
    target_profile_id: ProfileId | None = None
    new_profile_hash: Sha256 | None = None
    """The hash the person saw when deciding."""
    model_selection: ModelSelectionRecord | None = None


register_decision_payload(DecisionKind.POLICY_CHANGE, PolicyChangePayload)


class PolicyAnswerEndpoint(StrictModel):
    question_kind: Literal["approve_endpoint"]
    approve_endpoint: bool
    endpoint_id: str
    reason: str


class PolicyAnswerClassRow(StrictModel):
    question_kind: Literal["add_class_row"]
    field_path: str
    policy_class: EntryClass
    reason: str


class PolicyAnswerClear(StrictModel):
    question_kind: Literal["clear_security_event"]
    event_id: str
    clear: bool
    reason: str


class PolicyAnswerCapability(StrictModel):
    question_kind: Literal["set_private_capability"]
    specialist: SpecialistId
    tool: str | None = None
    validated: bool
    reason: str


# --- P.2.7 Eval-harness file seam (compare_runs input) and the parity report ---------------------

EvalMode = Literal["agentic", "pipeline"]
FieldScore = Literal["exact", "tolerance_ok", "wrong", "omitted", "hallucinated"]


class EvalFieldScore(StrictModel):
    field_type: str
    score: FieldScore
    """Omission is not hallucination (ExtractBench rule, DOC2 §S.10.3)."""


class EvalItemResult(StrictModel):
    """One emitted finding, or one gold key with no finding (`finding_type` None)."""

    subject_key: SubjectKey
    finding_type: str | None
    severity: Severity | None
    outcome_digest: str | None
    correct: bool | None
    """None: no gold row for this key (an extra finding)."""
    dangerous_error: bool = False
    field_scores: list[EvalFieldScore] = Field(default_factory=list[EvalFieldScore])
    claims_total: int = 0
    claims_first_pass_verified: int = 0
    unsupported_claims: int = 0
    json_valid_first_try: bool | None = None
    json_valid_after_repair: bool | None = None
    wrong_valid_schema: bool | None = None


class LatencySample(StrictModel):
    per_llm_call_ms: list[int]
    specialist_run_ms: int
    end_to_end_ms: int | None = None
    cold: bool = False
    tool_calls: int | None = None
    repairs: int | None = None
    tokens_used: int | None = None
    cost_usd: Decimal | None = None


class EvalCaseResult(StrictModel):
    eval_run_id: str
    case_id: str
    specialist: SpecialistId
    repeat: int = Field(ge=1, le=5)
    case_answerable: bool
    status: Status
    abstained: bool
    """abstained := status in {abstained, needs_human}."""
    run_id: str
    correlation_id: str
    profile_hash: Sha256
    prompt_version: str
    rule_pack_version: str
    mode: EvalMode
    items: list[EvalItemResult]
    latency: LatencySample
    tokens_per_s: Decimal | None = None
    vram_peak_mb: int | None = None
    ctx_tokens: int | None = None


class EvalModelEntryView(StrictModel):
    """The public part of a core/llm ModelEntry in an eval manifest (no base_url, no key env)."""

    alias: str
    location: str
    provider: str
    model_id: str
    family: str | None = None
    weights_sha256: Sha256 | None = None
    quant: str | None = None


class EvalHardwareProfile(StrictModel):
    """Hardware recorded in an eval manifest."""

    gpu: str | None = None
    vram_mb: int | None = None
    cpu: str | None = None
    ram_mb: int | None = None


class EvalRunManifest(StrictModel):
    eval_run_id: str
    case_set_hash: Sha256
    protocol_hash: Sha256 | None
    profile_hash: Sha256
    models: list[EvalModelEntryView]
    hardware: EvalHardwareProfile | None
    n_cases: int
    repeats: int
    specialists: list[SpecialistId]
    created_at: datetime
    superseded_by: str | None = None
    baseline_provider_model_pinned_on: date | None = None
    """BYOK model_id pin date (DOC2 §S.10.3 metadata)."""


class ReportSide(OpenModel):
    eval_run_id: str | None
    run_id: str | None
    profile_hash: Sha256
    models: list[ModelEntryView]
    hardware: HardwareProfile | None = None
    prompt_versions: dict[str, str]
    rule_pack_versions: dict[str, str]


class ParityReport(OpenModel):
    """reports/parity_<report_id>.json (DOC2 §S.10.3 format)."""

    report_id: str
    comparison_kind: ComparisonKind
    case_set_hash: str
    baseline: ReportSide
    candidate: ReportSide
    rows: list[ParityRow]
    pd20_fired: bool
    pd20_specialists: list[SpecialistId] = Field(default_factory=list[SpecialistId])
    disclosure_text: str
    created_at: datetime
    report_sha256: Sha256
