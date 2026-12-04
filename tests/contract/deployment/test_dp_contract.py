"""Private-deployment contract (DOC3-private_deployment §P.2, §P.11 Contract): round-trip,
strictness, P.2.2 validators, registries, PolicyChangePayload registration (CR-03), the
ProfileView field list (CR-02) and the re-exports kept for earlier import paths."""

from __future__ import annotations

import inspect
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, get_args

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from pydantic import BaseModel, ValidationError

from amber.core.contract.base import OpenModel, StrictModel
from amber.core.contract.decisions import DECISION_PAYLOADS, HumanDecision
from amber.core.contract.export import all_models
from amber.core.contract.ids import subject_key
from amber.core.contract.registries import DecisionKind, ErrorCode
from amber.core.contract.tasks import deployment as dp
from tests.contract.strategies import for_model

SHA = "sha256:" + "a" * 64
MODELS: list[type[BaseModel]] = [
    obj
    for name in dp.__all__
    if isinstance(obj := getattr(dp, name), type) and issubclass(obj, BaseModel)
]
INPUTS = [m for m in MODELS if issubclass(m, StrictModel)]
OUTPUTS = [m for m in MODELS if issubclass(m, OpenModel)]
FINDING_TYPES = set(get_args(dp.DeploymentFindingType))

CHECK: dict[str, Any] = {"profile_id": "private"}
AUDIT: dict[str, Any] = {"run_ref": {"correlation_id": "COR-1"}, "capture_ref": "capture:CAP-1"}
COMPARE: dict[str, Any] = {
    "baseline_eval_run_id": "EVAL-A",
    "candidate_eval_run_id": "EVAL-B",
    "case_set_hash": SHA,
}
TASKS: list[tuple[type[StrictModel], dict[str, Any]]] = [
    (dp.CheckProfileTask, CHECK),
    (dp.AuditRunTask, AUDIT),
    (dp.CompareRunsTask, COMPARE),
]
LOCAL_ENTRY: dict[str, Any] = {
    "alias": "mid",
    "location": "LOCAL",
    "provider": "llamacpp",
    "base_url": "http://llm:8080/v1",
    "model_id": "syn-mid",
    "weights_sha256": SHA,
    "ctx_tokens": 8192,
    "licence": "apache-2.0",
    "decision_ref": "HD-1",
    "basis": "no_public_default",
}
INTENT: dict[str, Any] = {
    "run_id": "RUN-1",
    "request_id": "REQ-1",
    "correlation_id": "COR-1",
    "project_id": "P-1",
    "scope_id": "S-1",
    "caller": "vendor_discovery",
    "channel": "core.fetch",
    "call_kind": "fetch",
    "destination": "registry.example.invalid:443",
    "purpose": "fetch.page",
    "payload_hash": SHA,
    "payload_bytes": 10,
}
POLICY: dict[str, Any] = {
    "change_kind": "approve_endpoint",
    "subject_id": "registry-api",
    "approve": True,
    "reason": "synthetic",
}


# --- round-trip --------------------------------------------------------------------------------


@pytest.mark.parametrize("model", MODELS, ids=lambda m: m.__name__)
def test_model_json_model_roundtrip(model: type[BaseModel]) -> None:
    @settings(
        max_examples=25,
        deadline=None,
        suppress_health_check=[HealthCheck.filter_too_much, HealthCheck.too_slow],
    )
    @given(st.data())
    def check(data: st.DataObject) -> None:
        instance = data.draw(for_model(model))
        assert model.model_validate_json(instance.model_dump_json()) == instance
        assert model.model_validate(instance.model_dump()) == instance

    check()


def test_every_model_is_exported_once() -> None:
    names = {m.__name__ for m in all_models()}
    assert {m.__name__ for m in MODELS} <= names
    assert len(MODELS) == len({m.__name__ for m in MODELS})


def test_parity_tolerance_keeps_its_number_type_through_json() -> None:
    row = dp.ParityRow.model_validate(
        {
            "specialist": "bid_leveling",
            "field_type": "_all",
            "metric": "per_field_accuracy",
            "baseline_value": "0.9",
            "candidate_value": "0.88",
            "delta": "-0.02",
            "delta_ci95": ["-0.05", "0.01"],
            "n_items": 40,
            "tolerance": "0.03",
            "flag": "none",
        }
    )
    assert dp.ParityRow.model_validate_json(row.model_dump_json()).tolerance == row.tolerance
    rule = row.model_copy(update={"tolerance": "candidate<=baseline"})
    assert dp.ParityRow.model_validate_json(rule.model_dump_json()).tolerance == (
        "candidate<=baseline"
    )


# --- strictness ------------------------------------------------------------------------------


@pytest.mark.parametrize("model", INPUTS, ids=lambda m: m.__name__)
def test_inputs_forbid_extra_and_are_frozen(model: type[BaseModel]) -> None:
    assert model.model_config.get("extra") == "forbid"
    assert model.model_config.get("frozen") is True


@pytest.mark.parametrize(("model", "data"), TASKS, ids=lambda x: getattr(x, "__name__", ""))
def test_unknown_task_field_rejected(model: type[StrictModel], data: dict[str, Any]) -> None:
    with pytest.raises(ValidationError) as err:
        model.model_validate({**data, "price_view": True})
    assert err.value.errors()[0]["type"] == "extra_forbidden"
    task = model.model_validate(data)
    with pytest.raises(ValidationError):
        task.__setattr__("specialists", None)


@pytest.mark.parametrize("model", OUTPUTS, ids=lambda m: m.__name__)
def test_outputs_ignore_unknown_fields(model: type[BaseModel]) -> None:
    assert model.model_config.get("extra") == "ignore"


def test_payload_from_a_newer_minor_version_still_reads() -> None:
    payload = dp.EgressBlockedPayload.model_validate(
        {
            "caller": "vendor_discovery",
            "call_kind": "fetch",
            "destination": "h:443",
            "destination_class": "external",
            "calls_blocked": 1,
            "counts_by_rule": {"PD-2": 1},
            "counts_by_reason": {"NOT_IN_MANIFEST": 1},
            "first_seq": 3,
            "last_seq": 3,
            "added_in_1_1": "x",
        }
    )
    assert "added_in_1_1" not in payload.model_dump()


# --- P.2.2 validators ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "run_ref",
    [{}, {"request_id": "REQ-1", "correlation_id": "COR-1"}, {"eval_run_id": None}],
)
def test_run_ref_needs_exactly_one(run_ref: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="exactly one"):
        dp.RunRef.model_validate(run_ref)


@pytest.mark.parametrize("ref", ["/var/log/capture.pcap", "../x", "capture:a/b", "sha256:abc"])
def test_capture_ref_is_never_a_path(ref: str) -> None:
    with pytest.raises(ValidationError):
        dp.AuditRunTask.model_validate({**AUDIT, "capture_ref": ref})


def test_capture_ref_accepts_ids_and_hashes() -> None:
    for ref in ("capture:SYN-CAP_1", SHA):
        assert dp.AuditRunTask.model_validate({**AUDIT, "capture_ref": ref}).capture_ref == ref


def test_time_window_must_be_ordered() -> None:
    t = datetime(2026, 12, 4, tzinfo=UTC)
    with pytest.raises(ValidationError, match="end must be after start"):
        dp.TimeWindow(start=t, end=t)


def test_align_on_is_fixed_to_subject_key() -> None:
    assert dp.CompareRunsTask.model_validate(COMPARE).align_on == "subject_key"
    with pytest.raises(ValidationError):
        dp.CompareRunsTask.model_validate({**COMPARE, "align_on": "pair_key"})


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({}, "exactly one pair"),
        ({**COMPARE, "baseline_run_id": "R-1", "candidate_run_id": "R-2"}, "exactly one pair"),
        ({"baseline_eval_run_id": "EVAL-A", "candidate_eval_run_id": "EVAL-B"}, "case_set_hash"),
        ({"baseline_eval_run_id": "EVAL-A", "candidate_run_id": "R-2"}, "exactly one pair"),
    ],
)
def test_compare_runs_pair_rules(data: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        dp.CompareRunsTask.model_validate(data)


def test_compare_runs_defaults_and_run_pair() -> None:
    task = dp.CompareRunsTask.model_validate({"baseline_run_id": "R-1", "candidate_run_id": "R-2"})
    assert task.case_set_hash is None
    assert task.comparison_kind == "cloud_vs_private"
    assert task.latency_scope == ["per_llm_call", "per_specialist_run", "end_to_end"]
    assert (task.bootstrap_resamples, task.output_format) == (2000, "both")
    with pytest.raises(ValidationError):
        dp.CompareRunsTask.model_validate({**COMPARE, "bootstrap_resamples": 100})
    with pytest.raises(ValidationError):
        dp.CompareRunsTask.model_validate({**COMPARE, "latency_scope": []})


@pytest.mark.parametrize("profile_id", ["Private", "p", "private-native", "1cloud"])
def test_profile_id_pattern(profile_id: str) -> None:
    with pytest.raises(ValidationError):
        dp.CheckProfileTask(profile_id=profile_id)
    assert dp.CheckProfileTask(profile_id="private_native").profile_id == "private_native"


def test_check_profile_restricts_at_most_nine_specialists() -> None:
    with pytest.raises(ValidationError):
        dp.CheckProfileTask.model_validate({"specialists": ["bid_leveling"] * 10})


# --- P.2.3 / P.2.6 models ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("update", "message"),
    [
        ({"weights_sha256": None}, "need weights_sha256"),
        ({"api_key_env": "KEY_ENV"}, "carry no api_key_env"),
        ({"location": "CLOUD", "provider": "byok:vendor", "weights_sha256": None}, "need api_key"),
        ({"location": "CLOUD", "provider": "byok:vendor", "api_key_env": "K"}, "no weights_sha256"),
        ({"provider": "litellm"}, "pattern"),
        ({"ctx_tokens": 256}, "greater than or equal"),
        ({"basis": ""}, "at least 1"),
    ],
)
def test_model_entry_consistency(update: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        dp.ModelEntry.model_validate(LOCAL_ENTRY | update)


def test_model_entry_placeholder_and_family() -> None:
    entry = dp.ModelEntry.model_validate(LOCAL_ENTRY)
    assert entry.placeholder is True
    assert entry.family is None
    signed = dp.ModelEntry.model_validate(LOCAL_ENTRY | {"basis": "smoke-2026-12", "family": "q"})
    assert (signed.placeholder, signed.family) == (False, "q")


def test_allow_entry_has_no_unclassified_ceiling() -> None:
    base = {"entry_id": "brave.search", "kind": "search", "host": "h", "port": 443}
    entry = {**base, "max_class": "public", "decision_ref": "HD-1"}
    assert dp.AllowEntry.model_validate(entry).max_class == "public"
    with pytest.raises(ValidationError):
        dp.AllowEntry.model_validate({**entry, "max_class": "unclassified"})
    with pytest.raises(ValidationError):
        dp.AllowEntry.model_validate({**entry, "port": 0})


def test_egress_manifest_shape() -> None:
    manifest = dp.EgressManifest.model_validate(
        {
            "specialist_id": "coordinator",
            "version": "1.0.0",
            "entries": [
                {
                    "kind": "model",
                    "purpose": "llm.chat",
                    "destination_ref": "local:llm",
                    "max_class": "confidential",
                    "fields_sent": ["prompt.*"],
                }
            ],
        }
    )
    assert manifest.entries[0].purpose == "llm.chat"
    with pytest.raises(ValidationError):
        dp.EgressManifest.model_validate({"specialist_id": "nobody", "version": "1", "entries": []})


def test_call_intent_destination_and_limits() -> None:
    assert dp.CallIntent.model_validate(INTENT | {"destination": "local:llm"}).caller == (
        "vendor_discovery"
    )
    for bad in ({"destination": "https://h/x"}, {"payload_bytes": -1}, {"caller": "x"}):
        with pytest.raises(ValidationError):
            dp.CallIntent.model_validate(INTENT | bad)


def test_decision_allowed_and_error_code() -> None:
    base = {
        "rule_id": "PD-2",
        "destination_class": "external",
        "policy_class": "internal",
        "profile_hash": SHA,
    }
    blocked = dp.Decision.model_validate(
        base
        | {"decision": "block", "reason_code": "NOT_IN_MANIFEST", "error_code": "EGRESS_DENIED"}
    )
    assert blocked.allowed is False
    assert blocked.error_code == dp.DECISION_ERROR_CODE[blocked.reason_code]
    for decision in ("allow", "redact"):
        ok = dp.Decision.model_validate(base | {"decision": decision, "reason_code": "OK_LOCAL"})
        assert ok.allowed is True


def test_decision_error_code_covers_every_reason() -> None:
    assert set(dp.DECISION_ERROR_CODE) == set(dp.DecisionReason)
    oks = {r for r in dp.DecisionReason if r.value.startswith("OK_")}
    assert {r for r, code in dp.DECISION_ERROR_CODE.items() if code is None} == oks
    assert {code for code in dp.DECISION_ERROR_CODE.values() if code is not None} == {
        ErrorCode.POLICY_BLOCKED,
        ErrorCode.EGRESS_DENIED,
        ErrorCode.MODEL_UNAVAILABLE,
        ErrorCode.AUDIT_UNAVAILABLE,
        ErrorCode.INSUFFICIENT_EVIDENCE,
    }


# --- PolicyChangePayload through HumanDecision (CR-DOC3-private_deployment-03) ---------------


def _decision(payload: dict[str, Any]) -> HumanDecision:
    return HumanDecision(
        decision_id="HD-1",
        kind=DecisionKind.POLICY_CHANGE,
        subject_ref="registry-api",
        subject_hash=SHA,
        decided_by="human:1",
        decided_at=datetime(2026, 12, 4, tzinfo=UTC),
        decision=payload,
        reasons=["PD-2"],
    )


def test_policy_change_payload_is_registered() -> None:
    assert DECISION_PAYLOADS[DecisionKind.POLICY_CHANGE] is dp.PolicyChangePayload
    assert _decision(POLICY).payload() == dp.PolicyChangePayload.model_validate(POLICY)


@pytest.mark.parametrize(
    "bad",
    [
        {"change_kind": "grant_everything"},
        {"reason": ""},
        {"reason": "x" * 501},
        {"new_profile_hash": "sha256:short"},
        {"extra": 1},
    ],
)
def test_policy_change_payload_is_validated(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _decision(POLICY | bad)


def test_policy_change_carries_a_model_selection() -> None:
    selection = {
        "candidate_id": "C-1",
        "alias_scope": ["mid", "strong"],
        "model_id": "syn-mid",
        "weights_sha256": SHA,
        "source_repo": "syn/repo",
        "source_revision": "rev1",
        "quant": "Q4_K_M",
        "server_version": "b1",
        "protocol_hash": SHA,
        "smoke_report_sha256": SHA,
        "variant": "one_step",
        "hw_id": "HW-1",
    }
    payload = POLICY | {"change_kind": "record_model_selection", "model_selection": selection}
    parsed = _decision(payload).payload()
    assert isinstance(parsed, dp.PolicyChangePayload)
    assert parsed.model_selection is not None
    assert parsed.model_selection.alias_scope == ["mid", "strong"]


def test_policy_answers_are_discriminated_by_question_kind() -> None:
    answers: list[tuple[type[StrictModel], dict[str, Any]]] = [
        (
            dp.PolicyAnswerEndpoint,
            {"approve_endpoint": False, "endpoint_id": "e", "reason": "r"},
        ),
        (dp.PolicyAnswerClassRow, {"field_path": "a.b", "policy_class": "internal", "reason": "r"}),
        (dp.PolicyAnswerClear, {"event_id": "ev", "clear": True, "reason": "r"}),
        (
            dp.PolicyAnswerCapability,
            {"specialist": "product_discovery", "validated": False, "reason": "r"},
        ),
    ]
    kinds = ["approve_endpoint", "add_class_row", "clear_security_event", "set_private_capability"]
    for (model, data), kind in zip(answers, kinds, strict=True):
        assert model.model_validate({"question_kind": kind, **data})
        with pytest.raises(ValidationError):
            model.model_validate({"question_kind": "other", **data})
    with pytest.raises(ValidationError):
        dp.PolicyAnswerClassRow.model_validate(
            {"question_kind": "add_class_row", "field_path": "a", "policy_class": "unclassified"}
            | {"reason": "r"}
        )


# --- registries (P.2.1, P.2.4, P.2.5) --------------------------------------------------------


def test_registries_cover_every_finding_type() -> None:
    assert len(FINDING_TYPES) == 16
    assert set(dp.PAYLOAD_MODELS) == FINDING_TYPES
    assert set(dp.SUBJECT_FAMILY) == FINDING_TYPES
    assert set(dp.DEPLOYMENT_DEFAULT_SEVERITY) == FINDING_TYPES


def test_subject_family_for_ignores_the_payload() -> None:
    for type_ in FINDING_TYPES:
        assert dp.subject_family_for(type_, {"result": "fail"}) == dp.SUBJECT_FAMILY[type_]


def test_egress_call_types_share_one_subject() -> None:
    ids = {
        "run_key": "corr:C",
        "caller": "vendor_discovery",
        "call_kind": "fetch",
        "destination": "h",
    }
    types = ("manifest_undeclared_call", "egress_blocked", "egress_allowed", "redaction_applied")
    keys = {subject_key(dp.SUBJECT_FAMILY[t], ids) for t in types}
    assert len(keys) == 1


def test_families_are_outcome_free() -> None:
    outcomes = {"pass", "fail", "block", "allow", "blocking", "review", "info"}
    assert not outcomes & set(dp.SUBJECT_FAMILY.values())


def test_no_deployment_forbidden_vocabulary() -> None:
    """deployment/AGENTS.md: none of these words in an enum, finding, disclosure or doc string,
    across the contract module, `amber.deployment` and its config files."""
    root = Path(inspect.getfile(dp)).parents[5]
    files = [
        Path(inspect.getfile(dp)),
        *(root / "src" / "amber" / "deployment").rglob("*.py"),
        *(root / "config" / "profiles").glob("*.yaml"),
        *(root / "config" / "deployment").rglob("*.yaml"),
        *(root / "config" / "egress_manifests").glob("*.yaml"),
        root / "config" / "rulepacks" / "deployment.yaml",
    ]
    assert len(files) > 20
    pattern = re.compile(
        r"\b(guaranteed|approved|secure|compliant|certified|air-gapped)\b", re.IGNORECASE
    )
    hits = [
        f"{path.relative_to(root)}: {m.group(0)}"
        for path in files
        for m in pattern.finditer(path.read_text(encoding="utf-8"))
    ]
    assert hits == []


def test_process_metrics_are_parity_metrics() -> None:
    assert set(get_args(dp.ParityMetric)) >= dp.PROCESS_METRICS


def test_parity_gap_extends_parity_metric() -> None:
    assert issubclass(dp.ParityGapPayload, dp.ParityMetricPayload)


# --- ProfileView (CR-DOC3-private_deployment-02) and re-exports ------------------------------

PROFILE_VIEW_FIELDS = [
    "id",
    "hash",
    "kind",
    "version",
    "location_policy",
    "web_mode",
    "max_budgets",
    "handoff_gate",
    "max_parallel_units",
    "max_context",
    "flags",
    "specialists",
]


def test_profile_view_field_list_snapshot() -> None:
    assert list(dp.ProfileView.model_fields) == PROFILE_VIEW_FIELDS
    assert list(dp.BudgetCaps.model_fields) == ["tools", "tokens", "cost_usd", "wall_ms"]


def test_profile_view_bounds() -> None:
    caps = dp.BudgetCaps(tools=1, tokens=1, wall_ms=1)
    base: dict[str, Any] = {
        "id": "private",
        "hash": SHA,
        "kind": "private",
        "version": 1,
        "location_policy": "LOCAL_ONLY",
        "web_mode": "OFFLINE_SNAPSHOT_ONLY",
        "max_budgets": {"small": caps},
        "handoff_gate": "operator",
        "max_parallel_units": 4,
    }
    view = dp.ProfileView.model_validate(base)
    assert (view.max_context, view.flags, view.specialists) == (None, {}, {})
    for bad in ({"max_parallel_units": 17}, {"max_budgets": {"huge": caps}}, {"kind": "edge"}):
        with pytest.raises(ValidationError):
            dp.ProfileView.model_validate(base | bad)


def test_core_specialist_reexports_profile_view() -> None:
    from amber.core import specialist

    assert specialist.ProfileView is dp.ProfileView
    assert specialist.BudgetCaps is dp.BudgetCaps
    assert {"ProfileView", "BudgetCaps"} <= set(specialist.__all__)


def test_llm_models_reexports_model_entry() -> None:
    from amber.core import llm
    from amber.core.llm import models

    assert models.ModelEntry is dp.ModelEntry
    assert llm.ModelEntry is dp.ModelEntry
    assert models.PLACEHOLDER_BASIS == dp.PLACEHOLDER_BASIS
    assert models.Location == dp.Location


def test_eval_results_reexports_the_file_seam() -> None:
    from amber.eval import results

    assert results.EvalCaseResult is dp.EvalCaseResult
    assert results.EvalRunManifest is dp.EvalRunManifest
    assert results.EvalItemResult is dp.EvalItemResult
    assert results.EvalFieldScore is dp.EvalFieldScore
    assert results.LatencySample is dp.LatencySample
    assert results.ModelEntryView is dp.EvalModelEntryView
    assert results.HardwareProfile is dp.EvalHardwareProfile
    assert results.Mode == dp.EvalMode
