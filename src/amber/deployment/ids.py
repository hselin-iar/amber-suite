"""Rule ids, value-field names, run keys and subject ids (DOC3-private_deployment §P.1, §P.2.4,
§P.2.5). Contract names (`DecisionReason`, `SUBJECT_FAMILY`) come from `tasks/deployment.py`."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from amber.core.contract.tasks.deployment import SUBJECT_FAMILY, DecisionReason

__all__ = ["SUBJECT_FAMILY", "DecisionReason", "run_key", "subject_ids_for"]

PD_1 = "PD-1"
PD_2 = "PD-2"
PD_3 = "PD-3"
PD_4 = "PD-4"
PD_5 = "PD-5"
PD_6 = "PD-6"
PD_7 = "PD-7"
PD_8 = "PD-8"
PD_9 = "PD-9"
PD_10 = "PD-10"
PD_11 = "PD-11"
PD_12 = "PD-12"
PD_13 = "PD-13"
PD_14 = "PD-14"
PD_15 = "PD-15"
PD_16 = "PD-16"
PD_17 = "PD-17"
PD_18 = "PD-18"
PD_19 = "PD-19"
PD_20 = "PD-20"
PD_21 = "PD-21"
PD_22 = "PD-22"
PD_23 = "PD-23"

INV_1 = "INV-1"
INV_2 = "INV-2"
INV_3 = "INV-3"
INV_4 = "INV-4"
INV_5 = "INV-5"
INV_6 = "INV-6"
INV_7 = "INV-7"
INV_8 = "INV-8"

RT_01 = "RT-01"
RT_02 = "RT-02"
RT_03 = "RT-03"
RT_04 = "RT-04"
RT_05 = "RT-05"
RT_06 = "RT-06"
RT_07 = "RT-07"
RT_08 = "RT-08"
RT_09 = "RT-09"
RT_10 = "RT-10"
RT_11 = "RT-11"
RT_12 = "RT-12"

VF_PROFILE_ID = "profile_id"
VF_PROFILE_HASH = "profile_hash"
VF_ALLOWLIST_COUNT = "allowlist_count"
VF_ALLOWLIST_ENTRIES = "allowlist_entries"
VF_MODEL_ALIAS = "model_alias"
VF_PROVIDER = "provider"
VF_MODEL_ID = "model_id"
VF_WEIGHTS_SHA256 = "weights_sha256"
VF_QUANT = "quant"
VF_SERVER = "server"
VF_SERVER_VERSION = "server_version"
VF_CHAT_FORMAT = "chat_format"
VF_GPU_NAME = "gpu_name"
VF_VRAM_TOTAL_MB = "vram_total_mb"
VF_VRAM_PEAK_MB = "vram_peak_mb"
VF_CTX_TOKENS = "ctx_tokens_configured"
VF_CALLS_TOTAL = "calls_total"
VF_CALLS_BLOCKED = "calls_blocked"
VF_CALLS_ALLOWED_EXT = "calls_allowed_external"
VF_NON_LOCAL_PACKETS = "non_local_packets"
VF_LOG_ROWS = "log_rows"
VF_CHAIN_OK = "log_hash_chain_ok"
VF_METRIC = "metric"
VF_BASELINE = "baseline_value"
VF_CANDIDATE = "candidate_value"
VF_DELTA = "delta"
VF_TOLERANCE = "tolerance"
VF_N_ITEMS = "n_items"
VF_LAT_P50 = "latency_p50_ms"
VF_LAT_P95 = "latency_p95_ms"

LATENCY_METRICS = frozenset({"latency_p50_ms", "latency_p95_ms"})
"""Parity cells of these metrics add `scope` and `cold` to their subject ids (§P.2.5)."""


def run_key(
    *,
    correlation_id: str | None = None,
    request_id: str | None = None,
    eval_run_id: str | None = None,
) -> str:
    """`"corr:<id>"` | `"req:<id>"` | `"eval:<id>"`; exactly one id."""
    keys = [
        f"{prefix}:{value}"
        for prefix, value in (
            ("corr", correlation_id),
            ("req", request_id),
            ("eval", eval_run_id),
        )
        if value is not None
    ]
    if len(keys) != 1:
        raise ValueError("run_key needs exactly one of correlation_id, request_id, eval_run_id")
    return keys[0]


_SUBJECT_FIELDS: dict[str, tuple[str, ...]] = {
    "profile_active": ("profile_id",),
    "profile_invalid": ("profile_id", "violation_code"),
    "runtime_posture_check": ("profile_id", "check_id"),
    "manifest_undeclared_call": ("run_key", "caller", "call_kind", "destination"),
    "egress_blocked": ("run_key", "caller", "call_kind", "destination"),
    "egress_allowed": ("run_key", "caller", "call_kind", "destination"),
    "redaction_applied": ("run_key", "caller", "call_kind", "destination"),
    "model_registry_mismatch": ("profile_id", "alias"),
    "model_unavailable_event": ("run_key", "alias"),
    "audit_log_gap": ("run_key",),
    "canary_detected": ("run_key", "canary_set_id", "canary_id"),
    "anomaly_flag": ("run_key", "caller", "anomaly_kind"),
}


def subject_ids_for(type_: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    """The §P.2.5 subject ids of a finding, read from its payload (JSON form). Never a result,
    severity, rule id, flag, count or evidence id."""
    if type_ in _SUBJECT_FIELDS:
        return {name: payload[name] for name in _SUBJECT_FIELDS[type_]}
    if type_ == "secret_pattern_detected":
        first_kind = payload["locations"][0]["location_kind"] if payload["locations"] else "-"
        return {
            "run_key": payload["run_key"],
            "pattern_id": payload["pattern_id"],
            "location_kind": first_kind,
        }
    if type_ == "capture_discrepancy":
        return {"run_key": payload["run_key"], "capture_id": payload["capture_id"] or "-"}
    if type_ in ("parity_metric", "parity_gap"):
        row = payload["row"]
        ids = {
            "case_set_hash": payload["case_set_hash"],
            "specialist": row["specialist"],
            "field_type": row["field_type"],
            "metric": row["metric"],
        }
        if row["metric"] in LATENCY_METRICS:
            ids |= {"scope": row.get("scope"), "cold": row.get("cold")}
        return ids
    raise KeyError(type_)
