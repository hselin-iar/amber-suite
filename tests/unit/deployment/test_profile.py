"""Profile loader, profile hash, ProfileView and RT-01 (DOC3-private_deployment §P.3.1, §P.11)."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from amber.deployment.config import load_profile_file
from amber.deployment.models import ProfileInvalidError
from amber.deployment.profile import (
    default_request_mode,
    load_profile,
    resolve_decision_ref,
    web_mode_allows,
)
from tests.unit.deployment.dp_helpers import (
    CONFIG,
    NOW,
    SHA,
    FakeDecisions,
    copy_config,
    decision,
    read,
    write,
)


def test_profile_hash_stable_under_key_order(tmp_path: Path) -> None:
    root = copy_config(tmp_path)
    before = load_profile(root / "profiles" / "private.yaml", FakeDecisions(), now=NOW).hash
    for rel in ("profiles/private.yaml", "egress_manifests/bid_leveling.yaml"):
        data = read(root / rel)
        write(root / rel, dict(reversed(list(data.items()))))
    after = load_profile(root / "profiles" / "private.yaml", FakeDecisions(), now=NOW).hash
    assert after == before
    assert before.startswith("sha256:")
    assert len(before) == 71


def test_profile_hash_changes_with_manifest(tmp_path: Path) -> None:
    root = copy_config(tmp_path)
    path = root / "profiles" / "private.yaml"
    before = load_profile(path, FakeDecisions(), now=NOW).hash
    manifest = read(root / "egress_manifests" / "bid_leveling.yaml")
    manifest["entries"][0]["fields_sent"] = ["line_items.*"]
    write(root / "egress_manifests" / "bid_leveling.yaml", manifest)
    assert load_profile(path, FakeDecisions(), now=NOW).hash != before


@pytest.mark.parametrize(
    "rel",
    ["deployment/class_registry.yaml", "deployment/private_capabilities.yaml"],
)
def test_profile_hash_covers_registry_and_capabilities(tmp_path: Path, rel: str) -> None:
    root = copy_config(tmp_path)
    path = root / "profiles" / "private.yaml"
    before = load_profile(path, FakeDecisions(), now=NOW).hash
    data = read(root / rel) | {"basis": "no_public_default: edited"}
    write(root / rel, data)
    assert load_profile(path, FakeDecisions(), now=NOW).hash != before


def test_hybrid_redaction_is_hashed_into_hybrid_only(tmp_path: Path) -> None:
    root = copy_config(tmp_path)
    hybrid = load_profile(root / "profiles" / "hybrid.yaml", FakeDecisions(), now=NOW).hash
    cloud = load_profile(root / "profiles" / "cloud.yaml", FakeDecisions(), now=NOW).hash
    table = read(root / "deployment" / "hybrid_redaction.yaml") | {"version": "hr-0.1"}
    write(root / "deployment" / "hybrid_redaction.yaml", table)
    assert load_profile(root / "profiles" / "hybrid.yaml", FakeDecisions(), now=NOW).hash != hybrid
    assert load_profile(root / "profiles" / "cloud.yaml", FakeDecisions(), now=NOW).hash == cloud


def test_scanner_files_are_not_hashed_in(tmp_path: Path) -> None:
    root = copy_config(tmp_path)
    path = root / "profiles" / "private.yaml"
    before = load_profile(path, FakeDecisions(), now=NOW).hash
    data = read(root / "deployment" / "secret_patterns.yaml") | {"version": "sp-0.1"}
    write(root / "deployment" / "secret_patterns.yaml", data)
    assert load_profile(path, FakeDecisions(), now=NOW).hash == before


def test_profile_view_by_kind(tmp_path: Path) -> None:
    root = copy_config(tmp_path)
    private = load_profile(root / "profiles" / "private.yaml", FakeDecisions(), now=NOW)
    cloud = load_profile(root / "profiles" / "cloud.yaml", FakeDecisions(), now=NOW)
    assert private.view.location_policy == "LOCAL_ONLY"
    assert private.view.max_context == 16384
    assert private.view.hash == private.hash
    assert private.view.id == "private"
    assert cloud.view.location_policy == "CLOUD_ALLOWED"
    assert cloud.view.max_context is None
    assert set(private.view.max_budgets) == {"small", "medium", "large"}


def test_registry_version_must_match_the_class_registry(tmp_path: Path) -> None:
    root = copy_config(tmp_path)
    registry = read(root / "deployment" / "class_registry.yaml") | {"version": "cr-9"}
    write(root / "deployment" / "class_registry.yaml", registry)
    with pytest.raises(ProfileInvalidError, match="registry_version_mismatch"):
        load_profile(root / "profiles" / "private.yaml", FakeDecisions(), now=NOW)


def test_decision_ref_resolution(tmp_path: Path) -> None:
    root = copy_config(tmp_path)
    path = root / "profiles" / "cloud.yaml"
    unresolved = load_profile(path, FakeDecisions(), now=NOW)
    assert not unresolved.decision_refs_resolved
    assert {r.issue for r in unresolved.decision_refs} == {"unresolved"}

    profile_hash = unresolved.hash
    good = FakeDecisions(
        decision(
            "pending-profile-approval",
            change_kind="approve_profile",
            subject_id="cloud",
            new_profile_hash=profile_hash,
        ),
        decision("pending-nilesh-a5", change_kind="approve_endpoint", subject_id="byok-primary"),
    )
    loaded = load_profile(path, good, now=NOW)
    issues = {r.owner: r.issue for r in loaded.decision_refs}
    assert issues["profile:cloud"] is None
    assert issues["allow:byok-primary"] is None
    # one decision cannot cover a second subject
    assert issues["allow:byok-reviewer"] == "subject_mismatch"
    # an approve_endpoint decision cannot back a model ref
    assert issues["model:small"] == "wrong_change_kind"


def test_decision_must_fit_the_kind_of_ref() -> None:
    model_decision = FakeDecisions(
        decision("HD-M", change_kind="approve_model", subject_id="byok-primary")
    )
    result = resolve_decision_ref(
        model_decision, "HD-M", owner="allow:byok-primary", subject_id="byok-primary"
    )
    assert result.issue == "wrong_change_kind"
    selection = FakeDecisions(
        decision("HD-S", change_kind="record_model_selection", subject_id="mid")
    )
    assert (
        resolve_decision_ref(selection, "HD-S", owner="model:mid", subject_id="mid").issue is None
    )


def test_approval_fields_are_not_hashed(tmp_path: Path) -> None:
    root = copy_config(tmp_path)
    path = root / "profiles" / "private.yaml"
    before = load_profile(path, FakeDecisions(), now=NOW).hash
    signed = read(path) | {
        "decision_ref": "HD-SYN-9",
        "approved_by": "human:synthetic_owner",
        "approved_at": "2026-12-05T09:00:00Z",
    }
    write(path, signed)
    assert load_profile(path, FakeDecisions(), now=NOW).hash == before
    write(path, signed | {"max_parallel_units": 2})
    assert load_profile(path, FakeDecisions(), now=NOW).hash != before


@pytest.mark.parametrize(
    ("kwargs", "issue"),
    [
        ({"decided_by": "agent:planner"}, "not_a_named_human"),
        ({"decided_by": "human:"}, "not_a_named_human"),
        ({"approve": False}, "not_affirmed"),
        ({"subject_id": "other"}, "subject_mismatch"),
    ],
)
def test_decision_ref_rejections(kwargs: dict[str, Any], issue: str) -> None:
    base: dict[str, Any] = {"change_kind": "approve_endpoint", "subject_id": "byok-primary"}
    found = FakeDecisions(decision("HD-1", **(base | kwargs)))
    result = resolve_decision_ref(
        found, "HD-1", owner="allow:byok-primary", subject_id="byok-primary"
    )
    assert result.issue == issue


def test_profile_decision_needs_the_current_hash() -> None:
    stale = FakeDecisions(
        decision("HD-P", change_kind="approve_profile", subject_id="private", subject_hash=SHA)
    )
    current = "sha256:" + "b" * 64
    result = resolve_decision_ref(
        stale, "HD-P", owner="profile:private", subject_id="private", profile_hash_=current
    )
    assert result.issue == "subject_mismatch"


def test_expired_allow_entry_leaves_the_effective_allowlist(tmp_path: Path) -> None:
    root = copy_config(tmp_path)
    cloud = read(root / "profiles" / "cloud.yaml")
    cloud["allowlist"][1]["expires_at"] = (NOW - timedelta(days=1)).isoformat()
    write(root / "profiles" / "cloud.yaml", cloud)
    loaded = load_profile(root / "profiles" / "cloud.yaml", FakeDecisions(), now=NOW)
    assert loaded.expired_entries == ("byok-reviewer",)
    assert [e.entry_id for e in loaded.effective_allowlist] == ["byok-primary"]


def test_web_mode_semantics() -> None:
    assert web_mode_allows("ONLINE", "ONLINE")
    assert web_mode_allows("ONLINE", "OFFLINE_SNAPSHOT")
    assert web_mode_allows("OFFLINE_SNAPSHOT", "ONLINE")
    assert web_mode_allows("OFFLINE_SNAPSHOT_ONLY", "OFFLINE_SNAPSHOT")
    assert not web_mode_allows("OFFLINE_SNAPSHOT_ONLY", "ONLINE")
    assert default_request_mode("ONLINE") == "ONLINE"
    assert default_request_mode("OFFLINE_SNAPSHOT") == "OFFLINE_SNAPSHOT"
    assert default_request_mode("OFFLINE_SNAPSHOT_ONLY") == "OFFLINE_SNAPSHOT"
    assert load_profile_file(CONFIG / "profiles" / "private.yaml").web_mode == (
        "OFFLINE_SNAPSHOT_ONLY"
    )
