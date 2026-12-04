"""Private-deployment tables on shared MetaData (DOC3-private_deployment §P.5, §P.12; DOC2 §S.6).

`egress_log.channel` lives on the core `egress_log` table in `schema.py`. Extra columns beyond
DOC2 §S.6 come from the §P.2 models (`HardwareProfile.docker_version/notes`,
`CaptureSummary.compose_cidrs/host_background_packets/edge_drop_counter`,
`ParityReport.pd20_specialists`), so a row holds the whole model.
"""

from __future__ import annotations

from sqlalchemy import JSON, Boolean, Column, Float, Index, Integer, String, Table

from amber.core.store.schema import UtcDateTime, metadata

__all__ = [
    "capture_summary",
    "deployment_profile",
    "hardware_profile",
    "parity_report",
    "security_event",
    "smoke_test_result",
]

security_event = Table(
    "security_event",
    metadata,
    Column("event_id", String, primary_key=True),
    Column("ts", UtcDateTime(), nullable=False),
    Column("rule_id", String, nullable=False),
    Column("caller", String, nullable=False),
    Column("severity", String, nullable=False),
    Column("run_id", String, nullable=True),
    Column("payload_hash", String, nullable=True),
    Column("state", String, nullable=False),
    Column("cleared_by", String, nullable=True),
    Column("cleared_at", UtcDateTime(), nullable=True),
    Index(None, "state", "rule_id"),
)
"""PD-7/8/11/12 (and U2 posture) events; `state` open|cleared, cleared only by a named human."""

deployment_profile = Table(
    "deployment_profile",
    metadata,
    Column("profile_hash", String, primary_key=True),
    Column("profile_id", String, nullable=False),
    Column("version", Integer, nullable=False),
    Column("kind", String, nullable=False),
    Column("allowlist", JSON, nullable=False),
    Column("model_registry", JSON, nullable=False),
    Column("class_policy", JSON, nullable=False),
    Column("web_mode", String, nullable=False),
    Column("approved_by", String, nullable=False),
    Column("approved_at", UtcDateTime(), nullable=False),
    Column("decision_ref", String, nullable=False),
    Column("loaded_at", UtcDateTime(), nullable=False),
    Index(None, "profile_id", "version"),
)
"""One row per loaded profile version, keyed by its hash (§P.5 "hash unique")."""

hardware_profile = Table(
    "hardware_profile",
    metadata,
    Column("hw_id", String, primary_key=True),
    Column("os", String, nullable=False),
    Column("os_build", String, nullable=True),
    Column("gpu_name", String, nullable=True),
    Column("vram_total_mb", Integer, nullable=True),
    Column("driver_version", String, nullable=True),
    Column("cuda_version", String, nullable=True),
    Column("cpu", String, nullable=False),
    Column("ram_gb", Integer, nullable=False),
    Column("runtime", String, nullable=False),
    Column("docker_version", String, nullable=True),
    Column("notes", JSON, nullable=False),
)

smoke_test_result = Table(
    "smoke_test_result",
    metadata,
    Column("result_id", String, primary_key=True),
    Column("protocol_hash", String, nullable=False),
    Column("candidate_id", String, nullable=False),
    Column("variant", String, nullable=False),
    Column("repeat", Integer, nullable=False),
    Column("hw_id", String, nullable=False),
    Column("case_id", String, nullable=False),
    Column("case_answerable", Boolean, nullable=False),
    Column("field_scores", JSON, nullable=False),
    Column("json_valid_first", Boolean, nullable=False),
    Column("json_valid_after_repair", Boolean, nullable=True),
    Column("verifier_pass_claims", Integer, nullable=False),
    Column("claims_total", Integer, nullable=False),
    Column("abstained", Boolean, nullable=False),
    Column("dangerous_error", Boolean, nullable=False),
    Column("latency_ms_step1", Integer, nullable=False),
    Column("latency_ms_step2", Integer, nullable=True),
    Column("prompt_tokens", Integer, nullable=False),
    Column("completion_tokens", Integer, nullable=False),
    Column("tokens_per_s", Float, nullable=False),
    Column("vram_peak_mb", Integer, nullable=True),
    Column("ctx_tokens", Integer, nullable=False),
    Column("chat_format", String, nullable=True),
    Index(None, "protocol_hash", "candidate_id"),
)
"""`latency_ms_step2` / `json_valid_after_repair` are None for a one_step variant."""

parity_report = Table(
    "parity_report",
    metadata,
    Column("report_id", String, primary_key=True),
    Column("comparison_kind", String, nullable=False),
    Column("baseline_eval_run_id", String, nullable=True),
    Column("candidate_eval_run_id", String, nullable=True),
    Column("case_set_hash", String, nullable=False),
    Column("baseline_profile_hash", String, nullable=False),
    Column("candidate_profile_hash", String, nullable=False),
    Column("baseline_models", JSON, nullable=False),
    Column("candidate_models", JSON, nullable=False),
    Column("hw_id", String, nullable=True),
    Column("created_at", UtcDateTime(), nullable=False),
    Column("rows", JSON, nullable=False),
    Column("pd20_fired", Boolean, nullable=False),
    Column("pd20_specialists", JSON, nullable=False),
    Column("disclosure_text", String, nullable=False),
    Column("report_sha256", String, nullable=False, unique=True),
)

capture_summary = Table(
    "capture_summary",
    metadata,
    Column("capture_id", String, primary_key=True),
    Column("host_os", String, nullable=False),
    Column("tool", String, nullable=False),
    Column("window_start", UtcDateTime(), nullable=False),
    Column("window_end", UtcDateTime(), nullable=False),
    Column("interfaces", JSON, nullable=False),
    Column("filter", String, nullable=False),
    Column("compose_cidrs", JSON, nullable=False),
    Column("non_local_packets", Integer, nullable=False),
    Column("host_background_packets", Integer, nullable=False),
    Column("edge_drop_counter", Integer, nullable=True),
    Column("file_sha256", String, nullable=False),
)
