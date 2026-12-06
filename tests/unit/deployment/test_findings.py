"""FindingFactory (DOC3-private_deployment §P.2.4, §P.2.5, §P.11 `findings.py`). Synthetic only."""

from __future__ import annotations

import json
from typing import Any, cast

import pytest

from amber.core.contract import ids as core_ids
from amber.core.contract.tasks.deployment import (
    PAYLOAD_MODELS,
    SUBJECT_FAMILY,
    DeploymentFindingType,
)
from amber.deployment import ids
from amber.deployment.findings import (
    REVIEWER_ROLE,
    VALUE_FIELDS,
    DuplicateSubjectError,
    FindingFactory,
    severity_for,
)
from tests.unit.deployment.dp_helpers import REPO_ROOT, SHA

EV = ["E-SYNAAAAAAAAAAAAAAAAAAAAAAA"]
RUN = "corr:COR-SYN-1"
LOC = [{"location_kind": "log", "location_ref": "17", "count": 1}]
ROW: dict[str, Any] = {
    "specialist": "lead_time_prediction",
    "field_type": "_all",
    "metric": "per_field_accuracy",
    "baseline_value": "0.9",
    "candidate_value": "0.8",
    "delta": "-0.1",
    "delta_ci95": ["-0.2", "0.0"],
    "n_items": 40,
    "tolerance": "0.05",
    "flag": "review",
}
CALL = {
    "run_key": RUN,
    "caller": "vendor_prequalification",
    "call_kind": "fetch",
    "destination": "registry.example.invalid",
}

PAYLOADS: dict[str, dict[str, Any]] = {
    "profile_active": {
        "profile_id": "private",
        "profile_hash": SHA,
        "profile_kind": "private",
        "version": 1,
        "web_mode": "OFFLINE_SNAPSHOT_ONLY",
        "allowlist_count": 0,
        "allowlist_entries": [],
        "model_registry": [],
        "class_registry_version": "1.0.0",
        "manifest_hashes": {},
    },
    "profile_invalid": {
        "profile_id": "private",
        "profile_hash": SHA,
        "violation_code": "INV-1",
        "detail_code": "private_allowlist_not_empty",
    },
    "runtime_posture_check": {
        "profile_id": "private",
        "profile_hash": SHA,
        "check_id": "RT-10",
        "result": "pass",
        "evidence_kind": "host_capture",
        "observed": {"non_local_packets": 0, "rule_present": True},
    },
    "manifest_undeclared_call": {
        **CALL,
        "count": 2,
        "first_seq": 3,
        "last_seq": 9,
        "rule_id": "PD-2",
    },
    "egress_blocked": {
        **CALL,
        "destination_class": "external",
        "calls_blocked": 2,
        "counts_by_rule": {"PD-2": 2},
        "counts_by_reason": {"EGRESS_DENIED": 2},
        "first_seq": 3,
        "last_seq": 9,
    },
    "egress_allowed": {
        **CALL,
        "calls_allowed_external": 4,
        "max_data_class": "public",
        "payload_bytes_total": 900,
        "first_seq": 1,
        "last_seq": 4,
    },
    "redaction_applied": {**CALL, "rows": 2, "redaction_map_hash": SHA, "fields_masked": 3},
    "model_registry_mismatch": {
        "profile_id": "private",
        "alias": "mid",
        "mismatch_kind": "weights_hash_mismatch",
        "model_id": "syn-mid",
        "expected_sha256": SHA,
        "observed_sha256": "sha256:" + "c" * 64,
    },
    "model_unavailable_event": {
        "run_key": RUN,
        "alias": "mid",
        "provider": "llamacpp",
        "count": 1,
        "first_seq": 5,
        "error_kind": "oom",
        "external_rows_after": 0,
    },
    "audit_log_gap": {
        "run_key": RUN,
        "gap_kind": "chain_break",
        "first_bad_seq": 12,
        "rows_checked": 30,
        "log_hash_chain_ok": False,
    },
    "canary_detected": {
        "run_key": RUN,
        "canary_set_id": "SYN-CANARY-01",
        "canary_id": "C-1",
        "home_scope_id": "S-A",
        "found_scope_id": "S-B",
        "locations": LOC,
    },
    "secret_pattern_detected": {"run_key": RUN, "pattern_id": "aws_key", "locations": LOC},
    "capture_discrepancy": {
        "run_key": RUN,
        "capture_id": "cap1",
        "discrepancy_kind": "non_local_packets",
        "non_local_packets": 3,
    },
    "anomaly_flag": {
        "run_key": RUN,
        "caller": "lead_time_prediction",
        "anomaly_kind": "rate",
        "observed": "70",
        "limit": "60",
        "window_s": 60,
    },
    "parity_metric": {
        "case_set_hash": SHA,
        "baseline_eval_run_id": "EV-1",
        "candidate_eval_run_id": "EV-2",
        "row": ROW,
    },
    "parity_gap": {
        "case_set_hash": SHA,
        "baseline_eval_run_id": "EV-1",
        "candidate_eval_run_id": "EV-2",
        "row": ROW,
        "gap_kind": "accuracy_below_tolerance",
    },
}


def _t(type_: str) -> DeploymentFindingType:
    return cast("DeploymentFindingType", type_)


def _factory() -> FindingFactory:
    return FindingFactory(parity_cuts=(20, 100))


def test_every_type_is_covered() -> None:
    assert set(PAYLOADS) == set(PAYLOAD_MODELS) == set(VALUE_FIELDS) == set(REVIEWER_ROLE)


@pytest.mark.parametrize("type_", sorted(PAYLOADS))
def test_values_and_payload_agree(type_: str) -> None:
    f = _factory().build(_t(type_), PAYLOADS[type_], statement="SYN", evidence_ids=EV)
    data = PAYLOAD_MODELS[type_].model_validate(f.payload).model_dump(mode="json")
    for value in f.values:
        paths = dict(VALUE_FIELDS[type_])
        if value.field in paths:
            node: Any = data
            for key in paths[value.field]:
                node = node[key]
            expected = node
        else:  # a posture check's observed fact
            expected = data["observed"][value.field]
        assert value.value == expected, value.field
        assert value.status == "ok"
        assert value.evidence_ids == EV
    assert len({v.field for v in f.values}) == len(f.values)


@pytest.mark.parametrize("type_", sorted(PAYLOADS))
def test_subject_key_is_outcome_free(type_: str) -> None:
    payload = PAYLOADS[type_]
    f = _factory().build(_t(type_), payload, statement="SYN", evidence_ids=EV)
    data = PAYLOAD_MODELS[type_].model_validate(payload).model_dump(mode="json")
    sids = ids.subject_ids_for(type_, data)
    assert f.subject_key == core_ids.subject_key(SUBJECT_FAMILY[type_], sids)
    assert f.finding_id == core_ids.finding_id(type_, sids, EV)
    other_ev = _factory().build(
        _t(type_),
        payload,
        statement="X",
        evidence_ids=["E-OTHER"],
        severity="blocking",
    )
    assert other_ev.subject_key == f.subject_key  # evidence, severity, statement never enter it
    assert f.reviewer_role == REVIEWER_ROLE[type_]


@pytest.mark.parametrize(
    ("type_", "change"),
    [
        ("runtime_posture_check", {"result": "fail"}),
        ("egress_blocked", {"calls_blocked": 5, "counts_by_rule": {"PD-3": 5}}),
        ("manifest_undeclared_call", {"rule_id": "PD-6", "count": 7}),
        ("audit_log_gap", {"gap_kind": "missing_seq", "log_hash_chain_ok": True}),
        ("anomaly_flag", {"observed": "999"}),
        ("parity_gap", {"pd20_fired": True, "gap_kind": "dangerous_error_excess"}),
    ],
)
def test_result_rule_and_counts_do_not_change_subject(type_: str, change: dict[str, Any]) -> None:
    a = _factory().build(_t(type_), PAYLOADS[type_], statement="SYN", evidence_ids=EV)
    b = _factory().build(_t(type_), {**PAYLOADS[type_], **change}, statement="SYN", evidence_ids=EV)
    assert a.subject_key == b.subject_key


def test_egress_call_types_share_a_subject() -> None:
    fac = _factory()
    keys = {
        fac.build(_t(t), PAYLOADS[t], statement="SYN", evidence_ids=EV).subject_key
        for t in (
            "manifest_undeclared_call",
            "egress_blocked",
            "egress_allowed",
            "redaction_applied",
        )
    }
    assert len(keys) == 1


def test_duplicate_subject_rejected() -> None:
    fac = _factory()
    fac.build("egress_blocked", PAYLOADS["egress_blocked"], statement="SYN", evidence_ids=EV)
    with pytest.raises(DuplicateSubjectError):
        fac.build(
            "egress_blocked",
            {**PAYLOADS["egress_blocked"], "calls_blocked": 9},
            statement="SYN",
            evidence_ids=["E-OTHER"],
        )
    # same subject, different type: allowed (one per family, subject_ids, type)
    fac.build("egress_allowed", PAYLOADS["egress_allowed"], statement="SYN", evidence_ids=EV)
    # a fresh factory (new envelope) starts empty
    _factory().build("egress_blocked", PAYLOADS["egress_blocked"], statement="SYN", evidence_ids=EV)


def test_invalid_payload_and_no_evidence_refused() -> None:
    with pytest.raises(ValueError, match="no evidence"):
        _factory().build("audit_log_gap", PAYLOADS["audit_log_gap"], statement="S", evidence_ids=[])
    with pytest.raises(ValueError, match="gap_kind"):
        _factory().build(
            "audit_log_gap",
            {**PAYLOADS["audit_log_gap"], "gap_kind": "bogus"},
            statement="S",
            evidence_ids=EV,
        )


def test_missing_value_is_missing_and_cites_nothing() -> None:
    payload = {k: v for k, v in PAYLOADS["profile_invalid"].items() if k != "profile_hash"}
    f = _factory().build("profile_invalid", payload, statement="SYN", evidence_ids=EV)
    by_field = {v.field: v for v in f.values}
    assert by_field["profile_hash"].status == "missing"
    assert by_field["profile_hash"].value is None
    assert by_field["profile_hash"].evidence_ids == []
    assert by_field["profile_id"].status == "ok"
    assert "profile_hash" not in f.payload  # unset fields are omitted from the payload


def test_value_status_override() -> None:
    f = _factory().build(
        "runtime_posture_check",
        PAYLOADS["runtime_posture_check"],
        statement="SYN",
        evidence_ids=EV,
        value_status={"non_local_packets": "stale"},
    )
    by_field = {v.field: v for v in f.values}
    assert by_field["non_local_packets"].status == "stale"
    assert "rule_present" not in by_field  # not a DOC2 value field
    with pytest.raises(ValueError, match="not in"):
        _factory().build(
            "audit_log_gap",
            PAYLOADS["audit_log_gap"],
            statement="S",
            evidence_ids=EV,
            value_status={"gpu_name": "stale"},
        )


def test_severity_rules() -> None:
    assert severity_for("runtime_posture_check", {"result": "pass"}) == "info"
    assert severity_for("runtime_posture_check", {"result": "skipped"}) == "info"
    assert severity_for("runtime_posture_check", {"result": "fail"}) == "blocking"
    assert severity_for("parity_gap", {"pd20_fired": False}) == "review"
    assert severity_for("parity_gap", {"pd20_fired": True}) == "blocking"
    assert (
        severity_for("capture_discrepancy", {"discrepancy_kind": "non_local_packets"}) == "blocking"
    )
    assert severity_for("capture_discrepancy", {"discrepancy_kind": "capture_missing"}) == "review"
    assert severity_for("capture_discrepancy", {"discrepancy_kind": "window_mismatch"}) == "review"
    assert severity_for("egress_blocked", {}) == "review"
    assert severity_for("profile_invalid", {}) == "blocking"


def test_default_confidence_per_type() -> None:
    fac = _factory()
    posture = fac.build(
        "runtime_posture_check", PAYLOADS["runtime_posture_check"], statement="SYN", evidence_ids=EV
    )
    assert (posture.confidence.method, posture.confidence.band) == ("capture_summary_parse", "high")
    parity = fac.build(
        "parity_metric",
        {**PAYLOADS["parity_metric"], "row": {**ROW, "n_items": 5}},
        statement="SYN",
        evidence_ids=EV,
    )
    assert parity.confidence.band == "low"
    with pytest.raises(ValueError, match="band cuts"):
        FindingFactory().build(
            "parity_metric", PAYLOADS["parity_metric"], statement="SYN", evidence_ids=EV
        )


def test_golden_check_profile_finding_is_reproduced() -> None:
    env = json.loads(
        (REPO_ROOT / "fixtures/deployment/check_profile.envelope.json").read_text(encoding="utf-8")
    )
    golden = env["findings"][0]
    built = FindingFactory().build(
        "profile_active",
        golden["payload"],
        statement=golden["statement"],
        evidence_ids=golden["evidence_ids"],
    )
    assert built.model_dump(mode="json") == golden
