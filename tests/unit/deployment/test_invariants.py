"""INV-1..INV-8 static checks (DOC3-private_deployment §P.3.1, §P.11 `test_inv_*`)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from amber.deployment.config import (
    DeploymentRulePack,
    LogPolicy,
    ProfileFile,
    load_profile_file,
    load_rulepack,
)
from amber.deployment.models import InvariantViolation, ProfileInvalidError
from amber.deployment.profile import load_profile
from amber.deployment.rules import invariants as inv
from tests.unit.deployment.dp_helpers import CONFIG, NOW, FakeDecisions, copy_config, read, write

RULEPACK = load_rulepack(CONFIG / "rulepacks" / "deployment.yaml")
PRIVATE = CONFIG / "profiles" / "private.yaml"
CLOUD = CONFIG / "profiles" / "cloud.yaml"
ALLOW: dict[str, Any] = {
    "entry_id": "syn-host",
    "kind": "model",
    "host": "syn.example.invalid",
    "port": 443,
    "max_class": "public",
    "decision_ref": "HD-1",
}


def _profile(path: Path, **update: Any) -> dict[str, Any]:
    return read(path) | update


def _codes(violations: list[InvariantViolation]) -> list[tuple[str, str]]:
    return [(v.violation_code, v.detail_code) for v in violations]


def test_shipped_profiles_hold_every_static_invariant() -> None:
    for name in ("cloud", "hybrid", "private"):
        profile = load_profile_file(CONFIG / "profiles" / f"{name}.yaml")
        assert inv.check_profile_file(profile, RULEPACK) == []


def test_inv_1_private_allowlist_must_be_empty() -> None:
    with pytest.raises(ValidationError, match="INV-1/private_allowlist_not_empty"):
        ProfileFile.model_validate(_profile(PRIVATE, allowlist=[ALLOW]))
    cloud = ProfileFile.model_validate(_profile(CLOUD))
    assert inv.inv_1(cloud) == []


def test_inv_2_every_model_route_is_decidable() -> None:
    private = read(PRIVATE)
    private["model_registry"][0]["base_url"] = "http://203.0.113.9:8080/v1"
    profile = ProfileFile.model_validate(private)
    assert _codes(inv.inv_2(profile, ctx_reserve_tokens=512)) == [
        ("SCHEMA", "model_base_url_not_allowlisted")
    ]
    cloud = read(CLOUD)
    cloud["allowlist"] = [e for e in cloud["allowlist"] if e["entry_id"] != "byok-reviewer"]
    cloud["model_registry"][3]["base_url"] = "https://reviewer.example.invalid/v1"
    profile = ProfileFile.model_validate(cloud)
    found = inv.inv_2(profile, ctx_reserve_tokens=512)
    assert _codes(found) == [("SCHEMA", "model_base_url_not_allowlisted")]
    assert found[0].field_path == "/model_registry/3/base_url"


def test_inv_2_ctx_tokens_leave_the_reserve() -> None:
    profile = load_profile_file(PRIVATE)
    assert inv.inv_2(profile, ctx_reserve_tokens=16384 - 1024) == []
    assert ("SCHEMA", "ctx_tokens_below_reserve") in _codes(
        inv.inv_2(profile, ctx_reserve_tokens=16384 - 1023)
    )


def test_alias_is_registered_once() -> None:
    """A SCHEMA check; INV-3 ("a block is final") is tested on the guard in 12b
    (`test_no_retry_attached_to_block`)."""
    private = read(PRIVATE)
    private["model_registry"].append(private["model_registry"][0] | {"model_id": "TBD-other"})
    profile = ProfileFile.model_validate(private)
    assert _codes(inv.unique_aliases(profile)) == [("SCHEMA", "alias_registered_twice")]


CLOUD_ENTRY = {
    "location": "CLOUD",
    "weights_sha256": None,
    "api_key_env": "SYN_KEY",
    "provider": "byok:syn",
}


@pytest.mark.parametrize(
    ("update", "detail"),
    [(CLOUD_ENTRY, "private_cloud_model"), ({"alias": "vlm"}, "alias_unresolved")],
)
def test_inv_4_private_models_are_local_and_resolve(update: dict[str, Any], detail: str) -> None:
    private = read(PRIVATE)
    private["model_registry"][0] |= update
    with pytest.raises(ValidationError, match=f"INV-4/{detail}"):
        ProfileFile.model_validate(private)


def test_inv_4_vlm_may_be_absent_and_cloud_is_not_checked() -> None:
    assert inv.inv_4(load_profile_file(PRIVATE)) == []
    assert inv.inv_4(load_profile_file(CLOUD)) == []


def test_inv_5_external_rows_fsync_every_row() -> None:
    private = read(PRIVATE)
    private["log"]["external_fsync"] = "batched"
    with pytest.raises(ValidationError):
        ProfileFile.model_validate(private)
    profile = load_profile_file(PRIVATE)
    bypassed = profile.model_copy(
        update={"log": LogPolicy.model_construct(local_fsync_interval_ms=0, external_fsync="x")}
    )
    assert _codes(inv.inv_5(bypassed)) == [("INV-5", "external_fsync_not_every_row")]


def test_inv_6_log_has_no_content_field_and_token_limit_is_set() -> None:
    assert inv.inv_6(RULEPACK) == []

    class LogWithContent(BaseModel):
        jsonl_path: str
        prompt_text: str

    assert _codes(inv.inv_6(RULEPACK, LogWithContent)) == [("INV-6", "log_has_content_field")]
    without = DeploymentRulePack(
        version="v",
        hash=RULEPACK.hash,
        values={k: v for k, v in RULEPACK.values.items() if k != inv.SCANNER_TOKEN_LENGTH_KEY},
        bases={},
    )
    assert _codes(inv.inv_6(without)) == [("INV-6", "scanner_token_length_missing")]


def test_inv_7_private_has_no_exporter() -> None:
    with pytest.raises(ValidationError, match="INV-7/private_exporter_set"):
        ProfileFile.model_validate(
            _profile(PRIVATE, telemetry={"otel_endpoint": "http://otel:4317", "sinks": []})
        )
    with pytest.raises(ValidationError, match="INV-7/private_exporter_set"):
        ProfileFile.model_validate(
            _profile(PRIVATE, telemetry={"otel_endpoint": None, "sinks": ["jaeger"]})
        )
    cloud = ProfileFile.model_validate(
        _profile(CLOUD, telemetry={"otel_endpoint": "http://otel:4317", "sinks": []})
    )
    assert inv.inv_7(cloud) == []


def test_inv_8_in_flight_run_keeps_its_profile(tmp_path: Path) -> None:
    root = copy_config(tmp_path)
    started = load_profile(root / "profiles" / "private.yaml", FakeDecisions(), now=NOW)
    run_profile = (started.view.id, started.hash)
    assert inv.inv_8(run_profile, (started.view.id, started.hash)) == []

    changed = read(root / "profiles" / "private.yaml") | {"version": 2}
    write(root / "profiles" / "private.yaml", changed)
    now_seen = load_profile(root / "profiles" / "private.yaml", FakeDecisions(), now=NOW)
    assert _codes(inv.inv_8(run_profile, (now_seen.view.id, now_seen.hash))) == [
        ("INV-8", "profile_changed_in_flight")
    ]
    assert _codes(inv.inv_8(run_profile, ("cloud", started.hash))) == [
        ("INV-8", "profile_changed_in_flight")
    ]


@pytest.mark.parametrize(
    ("update", "code"),
    [
        ({"allowlist": [ALLOW]}, "INV-1"),
        ({"telemetry": {"otel_endpoint": "http://otel:4317", "sinks": []}}, "INV-7"),
    ],
)
def test_load_profile_refuses_load_time_invariants_with_profile_invalid(
    tmp_path: Path, update: dict[str, Any], code: str
) -> None:
    root = copy_config(tmp_path)
    write(root / "profiles" / "private.yaml", read(root / "profiles" / "private.yaml") | update)
    with pytest.raises(ProfileInvalidError) as err:
        load_profile(root / "profiles" / "private.yaml", FakeDecisions(), now=NOW)
    assert code in [v.violation_code for v in err.value.violations]


def test_load_profile_refuses_inv_4_with_profile_invalid(tmp_path: Path) -> None:
    root = copy_config(tmp_path)
    private = read(root / "profiles" / "private.yaml")
    private["model_registry"] = [e for e in private["model_registry"] if e["alias"] != "checker"]
    write(root / "profiles" / "private.yaml", private)
    with pytest.raises(ProfileInvalidError) as err:
        load_profile(root / "profiles" / "private.yaml", FakeDecisions(), now=NOW)
    assert [(v.violation_code, v.detail_code) for v in err.value.violations] == [
        ("INV-4", "alias_unresolved")
    ]


def test_private_requires_offline_snapshot_only() -> None:
    profile = ProfileFile.model_validate(_profile(PRIVATE, web_mode="ONLINE"))
    assert _codes(inv.private_web_mode(profile)) == [
        ("SCHEMA", "private_web_mode_not_offline_only")
    ]


def test_loader_refuses_a_profile_with_any_violation(tmp_path: Path) -> None:
    root = copy_config(tmp_path)
    private = read(root / "profiles" / "private.yaml") | {"web_mode": "OFFLINE_SNAPSHOT"}
    write(root / "profiles" / "private.yaml", private)
    with pytest.raises(ProfileInvalidError) as err:
        load_profile(root / "profiles" / "private.yaml", FakeDecisions(), now=NOW)
    assert [v.detail_code for v in err.value.violations] == ["private_web_mode_not_offline_only"]
    assert "SCHEMA/private_web_mode_not_offline_only" in str(err.value)
