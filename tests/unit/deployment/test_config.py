"""Policy config loaders (DOC3-private_deployment §P.3.1, §P.3.3): every shipped file loads, a
rule-pack leaf without a basis fails, placeholders stay visible."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from amber.deployment.config import (
    is_placeholder,
    load_canary_set,
    load_class_registry,
    load_hybrid_redaction,
    load_private_capabilities,
    load_profile_file,
    load_rulepack,
    load_secret_patterns,
)
from amber.deployment.rules.invariants import CTX_RESERVE_KEY, SCANNER_TOKEN_LENGTH_KEY
from tests.unit.deployment.dp_helpers import CONFIG

DEPLOYMENT = CONFIG / "deployment"


def test_every_shipped_deployment_file_loads() -> None:
    for name in ("cloud", "hybrid", "private"):
        assert load_profile_file(CONFIG / "profiles" / f"{name}.yaml").profile_id == name
    assert load_class_registry(DEPLOYMENT / "class_registry.yaml").rows == {}
    assert load_secret_patterns(DEPLOYMENT / "secret_patterns.yaml").patterns == []
    canaries = [load_canary_set(p) for p in sorted((DEPLOYMENT / "canaries").glob("*.yaml"))]
    assert [c.canary_set_id for c in canaries] == ["SYN-CANARY-01"]
    assert load_hybrid_redaction(DEPLOYMENT / "hybrid_redaction.yaml").rules == []
    load_private_capabilities(DEPLOYMENT / "private_capabilities.yaml")


def test_unsigned_files_are_marked_placeholders() -> None:
    for basis in (
        load_class_registry(DEPLOYMENT / "class_registry.yaml").basis,
        load_secret_patterns(DEPLOYMENT / "secret_patterns.yaml").basis,
        load_canary_set(DEPLOYMENT / "canaries" / "SYN-CANARY-01.yaml").basis,
        load_hybrid_redaction(DEPLOYMENT / "hybrid_redaction.yaml").basis,
        load_private_capabilities(DEPLOYMENT / "private_capabilities.yaml").basis,
    ):
        assert is_placeholder(basis)
    for entry in load_profile_file(CONFIG / "profiles" / "private.yaml").model_registry:
        assert entry.placeholder


def test_rulepack_values_and_placeholders() -> None:
    pack = load_rulepack(CONFIG / "rulepacks" / "deployment.yaml")
    assert pack[CTX_RESERVE_KEY] == 512
    assert pack[SCANNER_TOKEN_LENGTH_KEY] == 64
    assert pack["limits.calls_per_min_per_caller"] == 120
    assert pack["limits.blocked_per_run"] == 5
    assert pack["limits.new_destination_history_days"] == 7
    assert pack["limits.private_repairs"] == 1
    assert pack.placeholders() == [
        "limits.control_wait_s",
        "limits.instruction_patterns",
        "parity.min_repeats",
    ]
    assert pack.hash.startswith("sha256:")


@pytest.mark.parametrize(
    "leaf",
    ["{value: 1}", "{value: 1, basis: ''}", "{basis: x}", "1"],
)
def test_rulepack_leaf_without_basis_fails(tmp_path: Path, leaf: str) -> None:
    path = tmp_path / "deployment.yaml"
    path.write_text(f"version: t\nsettings:\n  limits.x: {leaf}\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"limits\.x needs \{value, basis\}"):
        load_rulepack(path)


def test_rulepack_needs_a_version(tmp_path: Path) -> None:
    path = tmp_path / "deployment.yaml"
    path.write_text("settings: {}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="needs a version"):
        load_rulepack(path)


def test_profile_id_must_equal_file_name(tmp_path: Path) -> None:
    path = tmp_path / "other.yaml"
    path.write_text((CONFIG / "profiles" / "cloud.yaml").read_text(), encoding="utf-8")
    with pytest.raises(ValueError, match="profile_id must equal the file name"):
        load_profile_file(path)


def test_unknown_profile_key_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "cloud.yaml"
    path.write_text(
        (CONFIG / "profiles" / "cloud.yaml").read_text() + "unknown_key: 1\n", encoding="utf-8"
    )
    with pytest.raises(ValidationError):
        load_profile_file(path)


def test_capabilities_fail_closed() -> None:
    caps = load_private_capabilities(DEPLOYMENT / "private_capabilities.yaml")
    assert caps.state("bid_leveling", "bid_leveling.level_bids") == "not_validated"
    assert caps.state("unknown_specialist", "x") == "not_validated"
