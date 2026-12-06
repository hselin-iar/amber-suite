"""Profile loader, profile hash, ProfileView builder and RT-01 decision-ref resolution
(DOC3-private_deployment §P.3.1).

`profile_hash = "sha256:" + sha256(canonical_json({"profile", "class_registry",
"manifests": {caller: hash}, "capabilities", "hybrid_redaction" (hybrid only)}))`. Secret
patterns, canaries and the rule pack are not hashed in (they are `DependsOn(kind="config")`).
Deliberate deviation from §P.3.1 (lead decision; CR candidate): the profile's own approval
fields `decision_ref`, `approved_by` and `approved_at` are left out of the hashed profile,
because the approval refers to the hash and recording it in the file must not change the hash.
Nothing here approves anything: approval is a `HumanDecision` written by `amber-deploy approve`.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Literal, Protocol
from urllib.parse import urlsplit

from amber.core.contract.base import Mode
from amber.core.contract.decisions import HumanDecision
from amber.core.contract.registries import DecisionKind
from amber.core.contract.tasks.deployment import (
    PolicyChangePayload,
    ProfileKind,
    ProfileView,
    WebMode,
)
from amber.deployment.config import (
    ClassRegistry,
    DeploymentRulePack,
    HybridRedactionTable,
    PrivateCapabilities,
    ProfileFile,
    config_hash,
    load_class_registry,
    load_hybrid_redaction,
    load_private_capabilities,
    load_profile_file,
    load_rulepack,
)
from amber.deployment.manifest import ManifestRegistry, load_manifests
from amber.deployment.models import (
    DecisionRefIssue,
    DecisionRefResult,
    InvariantViolation,
    LoadedProfile,
    ProfileInvalidError,
)
from amber.deployment.rules.invariants import check_profile_file

LOCATION_POLICY: dict[ProfileKind, Literal["LOCAL_ONLY", "CLOUD_ALLOWED", "HYBRID"]] = {
    "private": "LOCAL_ONLY",
    "cloud": "CLOUD_ALLOWED",
    "hybrid": "HYBRID",
}
LOCAL_LLM_HOST = "llm"
APPROVAL_FIELDS: set[str] = {"decision_ref", "approved_by", "approved_at"}
"""Not hashed: the approval of a profile refers to its hash (module docstring)."""
CHANGE_KINDS: dict[str, frozenset[str]] = {
    "profile": frozenset({"approve_profile"}),
    "allow": frozenset({"approve_endpoint"}),
    "model": frozenset({"approve_model", "record_model_selection"}),
}
"""RT-01: the `PolicyChangePayload.change_kind` that can back each kind of ref."""


class DecisionSource(Protocol):
    """Read access to human decisions by id (12d wires the store's DecisionRepo)."""

    def get(self, decision_id: str) -> HumanDecision | None: ...


def profile_hash(
    profile: ProfileFile,
    class_registry: ClassRegistry,
    manifests: ManifestRegistry,
    capabilities: PrivateCapabilities,
    hybrid_redaction: HybridRedactionTable | None = None,
) -> str:
    return config_hash(
        hash_inputs(profile, class_registry, manifests, capabilities, hybrid_redaction)
    )


def hash_inputs(
    profile: ProfileFile,
    class_registry: ClassRegistry,
    manifests: ManifestRegistry,
    capabilities: PrivateCapabilities,
    hybrid_redaction: HybridRedactionTable | None = None,
) -> dict[str, Any]:
    """What `profile_hash` hashes (§P.3.1), by input name."""
    inputs: dict[str, Any] = {
        "profile": profile.model_dump(mode="json", exclude=APPROVAL_FIELDS),
        "class_registry": class_registry.model_dump(mode="json"),
        "manifests": dict(sorted(manifests.hashes.items())),
        "capabilities": capabilities.model_dump(mode="json"),
    }
    if profile.kind == "hybrid":
        if hybrid_redaction is None:
            raise ValueError("a hybrid profile hashes its redaction table")
        inputs["hybrid_redaction"] = hybrid_redaction.model_dump(mode="json")
    return inputs


def load_hash_inputs(path: Path, config_dir: Path | None = None) -> dict[str, Any]:
    """The hash inputs of the profile at `path` as `load_profile` reads them (for the diff
    `amber-deploy approve` prints); `config_hash` of the result is `load_profile(...).hash`."""
    root = config_dir if config_dir is not None else path.parent.parent
    profile = load_profile_file(path, defer_invariants=True)
    return hash_inputs(
        profile,
        load_class_registry(root / "deployment" / "class_registry.yaml"),
        load_manifests(root / "egress_manifests"),
        load_private_capabilities(root / "deployment" / "private_capabilities.yaml"),
        load_hybrid_redaction(root / "deployment" / "hybrid_redaction.yaml")
        if profile.kind == "hybrid"
        else None,
    )


def build_view(profile: ProfileFile, hash_: str) -> ProfileView:
    """`ctx.profile`. `max_context` is the smallest configured `ctx_tokens` of the LOCAL entries
    served by `llm` in `private` (PD-17), None otherwise."""
    max_context: int | None = None
    if profile.kind == "private":
        local = [
            e.ctx_tokens
            for e in profile.model_registry
            if e.location == "LOCAL" and _host(e.base_url) == LOCAL_LLM_HOST
        ]
        max_context = min(local) if local else None
    return ProfileView(
        id=profile.profile_id,
        hash=hash_,
        kind=profile.kind,
        version=profile.version,
        location_policy=LOCATION_POLICY[profile.kind],
        web_mode=profile.web_mode,
        max_budgets=profile.limits,
        handoff_gate=profile.handoff_gate,
        max_parallel_units=profile.max_parallel_units,
        max_context=max_context,
        flags=profile.flags,
        specialists=profile.specialists,
    )


def web_mode_allows(web_mode: WebMode, requested: Mode) -> bool:
    """`OFFLINE_SNAPSHOT_ONLY` refuses an `ONLINE` request (WEB_MODE_FORBIDDEN); the other two
    modes allow both."""
    return not (web_mode == "OFFLINE_SNAPSHOT_ONLY" and requested == "ONLINE")


def default_request_mode(web_mode: WebMode) -> Mode:
    return "ONLINE" if web_mode == "ONLINE" else "OFFLINE_SNAPSHOT"


def resolve_decision_ref(
    decisions: DecisionSource,
    decision_ref: str,
    *,
    owner: str,
    subject_id: str,
    profile_hash_: str | None = None,
) -> DecisionRefResult:
    """RT-01 for one ref: a `policy_change` decision by a named human (`human:<name>`), of the
    change kind that fits the ref (`owner` prefix, `CHANGE_KINDS`), with `approve` true, about
    this subject; for the profile itself the decision's `new_profile_hash` or `subject_hash`
    equals the current profile hash."""
    decision = decisions.get(decision_ref)
    issue: DecisionRefIssue | None = None
    if decision is None:
        issue = "unresolved"
    elif decision.kind != DecisionKind.POLICY_CHANGE:
        issue = "not_policy_change"
    elif not _named_human(decision.decided_by):
        issue = "not_a_named_human"
    else:
        payload = PolicyChangePayload.model_validate(decision.decision)
        if payload.change_kind not in CHANGE_KINDS[owner.partition(":")[0]]:
            issue = "wrong_change_kind"
        elif not payload.approve:
            issue = "not_affirmed"
        elif profile_hash_ is not None:
            if profile_hash_ not in (payload.new_profile_hash, decision.subject_hash):
                issue = "subject_mismatch"
        elif payload.subject_id != subject_id:
            issue = "subject_mismatch"
    return DecisionRefResult(owner=owner, decision_ref=decision_ref, issue=issue)


def load_profile(
    path: Path,
    decisions: DecisionSource,
    *,
    now: datetime,
    config_dir: Path | None = None,
) -> LoadedProfile:
    """Load `config/profiles/<id>.yaml` with the files hashed into it. Refuses (raises
    `ProfileInvalidError`) on any static violation; reports RT-01 issues and drops expired
    allowlist entries from the effective allowlist."""
    root = config_dir if config_dir is not None else path.parent.parent
    profile = load_profile_file(path, defer_invariants=True)
    rulepack: DeploymentRulePack = load_rulepack(root / "rulepacks" / "deployment.yaml")
    registry = load_class_registry(root / "deployment" / "class_registry.yaml")
    manifests = load_manifests(root / "egress_manifests")
    capabilities = load_private_capabilities(root / "deployment" / "private_capabilities.yaml")
    redaction = (
        load_hybrid_redaction(root / "deployment" / "hybrid_redaction.yaml")
        if profile.kind == "hybrid"
        else None
    )

    violations = check_profile_file(profile, rulepack)
    if profile.class_policy.registry_version != registry.version:
        violations.append(
            InvariantViolation(
                "SCHEMA", "registry_version_mismatch", "/class_policy/registry_version"
            )
        )
    if violations:
        raise ProfileInvalidError(tuple(violations))

    hash_ = profile_hash(profile, registry, manifests, capabilities, redaction)
    refs = [
        resolve_decision_ref(
            decisions,
            profile.decision_ref,
            owner=f"profile:{profile.profile_id}",
            subject_id=profile.profile_id,
            profile_hash_=hash_,
        ),
        *(
            resolve_decision_ref(
                decisions, e.decision_ref, owner=f"allow:{e.entry_id}", subject_id=e.entry_id
            )
            for e in profile.allowlist
        ),
        *(
            resolve_decision_ref(
                decisions, m.decision_ref, owner=f"model:{m.alias}", subject_id=m.alias
            )
            for m in profile.model_registry
        ),
    ]
    expired = tuple(
        e.entry_id for e in profile.allowlist if e.expires_at is not None and e.expires_at <= now
    )
    return LoadedProfile(
        file=profile,
        hash=hash_,
        view=build_view(profile, hash_),
        effective_allowlist=tuple(e for e in profile.allowlist if e.entry_id not in expired),
        expired_entries=expired,
        decision_refs=tuple(refs),
    )


def _host(url: str) -> str:
    return urlsplit(url).hostname or ""


def _named_human(decided_by: str) -> bool:
    kind, _, name = decided_by.partition(":")
    return kind == "human" and bool(name.strip())


__all__ = [
    "LOCATION_POLICY",
    "DecisionSource",
    "build_view",
    "default_request_mode",
    "hash_inputs",
    "load_hash_inputs",
    "load_profile",
    "profile_hash",
    "resolve_decision_ref",
    "web_mode_allows",
]
