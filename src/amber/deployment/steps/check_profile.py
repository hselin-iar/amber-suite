"""Steps of `deployment.check_profile` (DOC3-private_deployment §P.3.9): load, invariants,
registry, posture, manifests. Zero model calls: every fact comes from the deployment runtime
(`current_runtime()`), config files, probe and host-facts files, and the request.

Each step reads `UnitState.data` (`CheckProfileRun`, built by the specialist's `pre_core`) and
adds checks_run rows, system-artefact evidence and findings built by the run's `FindingFactory`.
Statements and check messages are code templates holding ids, hashes, counts and enums only.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from contextvars import Token
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Final, cast

from pydantic import ValidationError

from amber.core.agent.pipeline import UnitState
from amber.core.contract.envelope import CheckRun
from amber.core.contract.tasks.deployment import (
    CheckProfileTask,
    DeploymentFindingType,
    ModelEntry,
    ModelEntryView,
)
from amber.core.specialist import RunContext
from amber.deployment import artefacts
from amber.deployment.artefacts import ArtefactKind, SystemArtefact
from amber.deployment.config import ProfileFile, load_manifest_file, load_profile_file
from amber.deployment.findings import FindingFactory, ValueStatus
from amber.deployment.guard.socket_hook import installed_mode
from amber.deployment.manifest import manifest_hash
from amber.deployment.models import InvariantViolation, PostureInputs, PostureResult
from amber.deployment.posture import facts_text
from amber.deployment.posture.probes import api_route_table, read_probe
from amber.deployment.posture.runner import run_runtime_checks
from amber.deployment.rules.invariants import check_profile_file
from amber.deployment.runtime import PROBE_MAX_AGE_KEY, DeploymentRuntime

__all__ = [
    "HOSTFACTS_MAX_AGE_KEY",
    "REQUIRED_ENV_KEY",
    "CheckProfileRun",
    "invariants",
    "load",
    "manifests",
    "model_registry",
    "posture",
    "posture_inputs",
    "runtime_inputs",
]

HOSTFACTS_MAX_AGE_KEY: Final = "posture.hostfacts_max_age_s"
REQUIRED_ENV_KEY: Final = "posture.required_env"
INV_CHECKS: Final = ("INV-1", "INV-2", "INV-4", "INV-5", "INV-6", "INV-7", "SCHEMA")
"""The static checks `rules.invariants.check_profile_file` runs (12a: INV-3 has no profile-level
part, INV-8 is a run-time check), one checks_run row each."""
_ZERO_SHA: Final = "0" * 64

STATEMENT_ACTIVE: Final = (
    "Profile {profile_id} (version {version}) is active with {allow} allowlist "
    "{allow_noun} and {models} model {model_noun}."
)
STATEMENT_INVALID: Final = "Profile {profile_id} fails {code} ({detail})."
STATEMENT_POSTURE: Final = {
    "pass": "Posture check {check_id} passed for profile {profile_id}.",
    "fail": "Posture check {check_id} failed for profile {profile_id} ({detail}).",
    "skipped": "Posture check {check_id} skipped for profile {profile_id} ({detail}).",
}
STATEMENT_WEIGHTS: Final = (
    "Model alias {alias} of profile {profile_id}: served weights hash differs from the registry."
)


@dataclass
class CheckProfileRun:
    """Run state of one check_profile call (`UnitState.data`)."""

    task: CheckProfileTask
    rt: DeploymentRuntime
    run_id: str
    token: Token[str | None]
    target_id: str
    active: bool
    factory: FindingFactory = field(default_factory=FindingFactory)
    file: ProfileFile | None = None
    profile_art: SystemArtefact | None = None
    invalid: bool = False
    incomplete: list[str] = field(default_factory=list[str])
    """Requested sub-checks that could not run (status `partial`)."""
    severities: dict[str, str] = field(default_factory=dict[str, str])
    """finding_id -> severity of every finding built, so a verifier drop keeps its severity."""

    @property
    def profile_hash(self) -> str | None:
        return self.rt.profile.hash if self.active else None

    @property
    def location(self) -> str:
        return f"config/profiles/{self.target_id}.yaml"


def _cite(
    run: CheckProfileRun, state: UnitState, kind: ArtefactKind, text: str, vhash: str | None = None
) -> tuple[SystemArtefact, str]:
    art = artefacts.mint(run_id=run.run_id, kind=kind, text=text, version_hash=vhash)
    ev = artefacts.evidence(art)
    state.evidence[ev.evidence_id] = ev
    return art, ev.evidence_id


def _cite_art(state: UnitState, art: SystemArtefact) -> str:
    ev = artefacts.evidence(art)
    state.evidence[ev.evidence_id] = ev
    return ev.evidence_id


def _row(state: UnitState, check_id: str, result: str, location: str | None, message: str) -> None:
    state.checks_run.append(
        CheckRun.model_validate(
            {"check_id": check_id, "result": result, "location": location, "message": message}
        )
    )


def _add(
    run: CheckProfileRun,
    state: UnitState,
    type_: DeploymentFindingType,
    payload: Mapping[str, Any],
    statement: str,
    evidence_ids: list[str],
    *,
    first: bool = False,
    value_default: ValueStatus | None = None,
) -> None:
    """Build and keep a finding; `first` puts it at the head (the profile_active headline)."""
    finding = run.factory.build(
        type_, payload, statement=statement, evidence_ids=evidence_ids, value_default=value_default
    )
    run.severities[finding.finding_id] = finding.severity
    if first:
        state.findings.insert(0, finding)
    else:
        state.findings.append(finding)


def _profile_text(file: ProfileFile, hash_: str | None, allow_count: int) -> str:
    return (
        f"profile_id={file.profile_id} kind={file.kind} version={file.version} "
        f"web_mode={file.web_mode} allowlist_count={allow_count} "
        f"model_entries={len(file.model_registry)} profile_hash={hash_ or '-'}"
    )


# --- steps ------------------------------------------------------------------------------------


def load(ctx: RunContext, state: UnitState) -> str:
    """The active profile comes from the runtime (loaded and hashed at start); another id is
    read from `config/profiles/<id>.yaml` and reported only, never activated."""
    run: CheckProfileRun = state.data
    if run.active:
        p = run.rt.profile
        run.file = p.file
        run.profile_art = artefacts.mint(
            run_id=run.run_id,
            kind="profile",
            text=_profile_text(p.file, p.hash, len(p.effective_allowlist)),
            version_hash=p.hash,
        )
        return "active"
    path = run.rt.config_root / "profiles" / f"{run.target_id}.yaml"
    try:
        raw_text = path.read_text(encoding="utf-8")
        run.file = load_profile_file(path, defer_invariants=True)
    except (OSError, ValidationError, ValueError) as exc:
        detail = (
            "profile_file_missing" if isinstance(exc, FileNotFoundError) else "profile_unreadable"
        )
        _, ev = _cite(run, state, "profile", f"profile_id={run.target_id} state={detail}")
        _row(state, "SCHEMA", "fail", run.location, detail)
        _add(
            run,
            state,
            "profile_invalid",
            {"profile_id": run.target_id, "violation_code": "SCHEMA", "detail_code": detail},
            STATEMENT_INVALID.format(profile_id=run.target_id, code="SCHEMA", detail=detail),
            [ev],
        )
        run.invalid = True
        return detail
    run.profile_art = artefacts.mint(
        run_id=run.run_id,
        kind="profile",
        text=_profile_text(run.file, None, len(run.file.allowlist)),
        version_hash=artefacts.text_hash(raw_text),
    )
    return "reported"


def invariants(ctx: RunContext, state: UnitState) -> int:
    """INV-1/2/4-7 and the schema checks over the profile file; one `profile_invalid` per
    violated code (the first violation's detail; every violation gets a checks_run row)."""
    run: CheckProfileRun = state.data
    if run.file is None or run.profile_art is None:
        return 0
    violations = check_profile_file(run.file, run.rt.rulepack)
    by_code: dict[str, list[InvariantViolation]] = {}
    for v in violations:
        by_code.setdefault(v.violation_code, []).append(v)
    for code in INV_CHECKS:
        found = by_code.get(code, [])
        message = ", ".join(v.detail_code for v in found) or "ok"
        _row(state, code, "fail" if found else "pass", run.location, message)
    if violations:
        run.invalid = True
        ev = _cite_art(state, run.profile_art)
        for code, found in by_code.items():
            first = found[0]
            _add(
                run,
                state,
                "profile_invalid",
                {
                    "profile_id": run.file.profile_id,
                    "profile_hash": run.profile_hash,
                    "violation_code": code,
                    "field_path": first.field_path,
                    "detail_code": first.detail_code,
                },
                STATEMENT_INVALID.format(
                    profile_id=run.file.profile_id, code=code, detail=first.detail_code
                ),
                [ev],
            )
    return len(violations)


def _norm(sha: str) -> str:
    return sha.removeprefix("sha256:").lower()


def _served_by_llm(entry: ModelEntry) -> bool:
    return entry.location == "LOCAL" and "//llm:" in entry.base_url


def model_registry(ctx: RunContext, state: UnitState) -> int:
    """PD-14 registry vs served weights (active `private` profile): an `llm` alias whose fresh
    probe reports a different sha256 than the registry is a `model_registry_mismatch`. A stale
    or missing probe proves nothing here; RT-05 fails on it."""
    run: CheckProfileRun = state.data
    rt = run.rt
    if not run.active or rt.profile.file.kind != "private":
        _row(state, "PD-14", "skipped", "registry", "not an active private profile")
        return 0
    probe = read_probe(
        rt.probe_dir, "llm", now=ctx.clock.now(), max_age_s=float(rt.rulepack[PROBE_MAX_AGE_KEY])
    )
    weights: Any = probe.data.get("weights") if probe.fresh else None
    observed: Any = (
        cast("dict[str, Any]", weights).get("sha256") if isinstance(weights, dict) else None
    )
    if not isinstance(observed, str):
        _row(state, "PD-14", "skipped", "registry", f"llm probe {probe.state}; see RT-05")
        return 0
    mismatches = 0
    for entry in rt.profile.file.model_registry:
        expected = entry.weights_sha256
        if not _served_by_llm(entry) or expected is None or _norm(expected) == _ZERO_SHA:
            continue
        if _norm(expected) == _norm(observed):
            continue
        mismatches += 1
        observed_sha = "sha256:" + _norm(observed)
        _, ev = _cite(
            run,
            state,
            "probe",
            facts_text(
                "PD-14",
                {
                    "service": "llm",
                    "profile_id": rt.profile.file.profile_id,
                    "alias": entry.alias,
                    "model_id": entry.model_id,
                    "sha256": observed_sha,
                },
            ),
        )
        _add(
            run,
            state,
            "model_registry_mismatch",
            {
                "profile_id": rt.profile.file.profile_id,
                "profile_hash": rt.profile.hash,
                "alias": entry.alias,
                "mismatch_kind": "weights_hash_mismatch",
                "model_id": entry.model_id,
                "expected_sha256": expected,
                "observed_sha256": observed_sha,
            },
            STATEMENT_WEIGHTS.format(alias=entry.alias, profile_id=rt.profile.file.profile_id),
            [ev],
        )
    _row(state, "PD-14", "fail" if mismatches else "pass", "registry", f"{mismatches} mismatches")
    return mismatches


def posture_inputs(ctx: RunContext, rt: DeploymentRuntime) -> PostureInputs:
    return runtime_inputs(
        rt,
        now=ctx.clock.now(),
        request_mode=str(ctx.request.mode),
        snapshot_id=ctx.request.snapshot_id,
    )


def runtime_inputs(
    rt: DeploymentRuntime, *, now: datetime, request_mode: str, snapshot_id: str | None
) -> PostureInputs:
    """The posture facts of the running stack, with or without a run (admission refresh)."""
    return PostureInputs(
        profile=rt.profile,
        now=now,
        probe_dir=rt.probe_dir,
        hostfacts_dir=rt.hostfacts_dir,
        config_root=rt.config_root,
        probe_max_age_s=float(rt.rulepack[PROBE_MAX_AGE_KEY]),
        hostfacts_max_age_s=float(rt.rulepack[HOSTFACTS_MAX_AGE_KEY]),
        required_env={str(k): str(v) for k, v in dict(rt.rulepack[REQUIRED_ENV_KEY]).items()},
        environ=os.environ,
        weights_verified=rt.weights.verified,
        request_mode=request_mode,
        snapshot_id=snapshot_id,
        api_route_table=api_route_table(),
        socket_guard_mode=installed_mode(),
    )


def _posture_finding(run: CheckProfileRun, state: UnitState, r: PostureResult) -> None:
    profile = run.rt.profile
    text = f"{r.source_text} profile_id={profile.file.profile_id} profile_hash={profile.hash}"
    _, ev = _cite(run, state, r.source_kind, text)
    _add(
        run,
        state,
        "runtime_posture_check",
        {
            "profile_id": profile.file.profile_id,
            "profile_hash": profile.hash,
            "check_id": r.check_id,
            "result": r.result,
            "skipped_reason": r.skipped_reason,
            "evidence_kind": r.evidence_kind,
            "observed": dict(r.observed),
            "fresh_until": r.fresh_until,
        },
        STATEMENT_POSTURE[r.result].format(
            check_id=r.check_id, profile_id=profile.file.profile_id, detail=r.detail
        ),
        [ev],
        value_default="missing" if r.result == "skipped" else ("stale" if r.stale else None),
    )
    _row(state, r.check_id, r.result, "posture", r.detail)


def posture(ctx: RunContext, state: UnitState) -> int:
    """RT-01..RT-12 over the running stack (active profile only; a reported profile is not
    running, so its posture is not observable)."""
    run: CheckProfileRun = state.data
    if not run.task.include_runtime_checks:
        _row(state, "RT", "skipped", "posture", "runtime checks not requested")
        return 0
    if not run.active:
        _row(
            state,
            "RT",
            "skipped",
            "posture",
            "profile not active; posture describes the running stack",
        )
        return 0
    results = run_runtime_checks(posture_inputs(ctx, run.rt), emit=ctx.events.emit)
    for r in results:
        _posture_finding(run, state, r)
    return len(results)


def _view(e: ModelEntry) -> ModelEntryView:
    return ModelEntryView(
        alias=e.alias,
        location=e.location,
        provider=e.provider,
        model_id=e.model_id,
        weights_sha256=e.weights_sha256,
        quant=e.quant,
        ctx_tokens_configured=e.ctx_tokens,
        server_version=e.server_version,
        chat_format=e.chat_format,
        licence=e.licence,
    )


def _manifest_hashes(run: CheckProfileRun, state: UnitState) -> dict[str, str]:
    directory: Path = run.rt.config_root / "egress_manifests"
    hashes: dict[str, str] = {}
    for path in sorted(directory.glob("*.yaml")):
        manifest = load_manifest_file(path)
        hashes[manifest.specialist_id] = manifest_hash(manifest)
    wanted = run.task.specialists
    if wanted is None:
        return hashes
    missing = [s for s in wanted if s not in hashes]
    for s in missing:
        _row(state, "MANIFEST", "fail", f"config/egress_manifests/{s}.yaml", "manifest_missing")
        run.incomplete.append(f"manifest:{s}")
    return {s: hashes[s] for s in wanted if s in hashes}


def manifests(ctx: RunContext, state: UnitState) -> int:
    """Manifest hashes (the requested specialists, or all), then `profile_active` for an active
    profile with no static violation."""
    run: CheckProfileRun = state.data
    hashes = _manifest_hashes(run, state)
    _row(state, "MANIFEST", "pass", "config/egress_manifests", f"{len(hashes)} manifests hashed")
    if not run.active or run.invalid or run.profile_art is None:
        return len(hashes)
    p = run.rt.profile
    # One artefact states every value the finding carries: the profile facts and the
    # manifest hashes (the verifier checks each cited evidence states the finding's values).
    evidence_ids = [_cite_art(state, run.profile_art)]
    if hashes:
        listed = " ".join(f"{k}={v}" for k, v in sorted(hashes.items()))
        evidence_ids = [
            _cite(run, state, "profile", f"{run.profile_art.text} manifests {listed}")[1]
        ]
    allow = len(p.effective_allowlist)
    models = len(p.file.model_registry)
    _add(
        run,
        state,
        "profile_active",
        first=True,
        payload={
            "profile_id": p.file.profile_id,
            "profile_hash": p.hash,
            "profile_kind": p.file.kind,
            "version": p.file.version,
            "web_mode": p.file.web_mode,
            "allowlist_count": allow,
            "allowlist_entries": [e.model_dump(mode="json") for e in p.effective_allowlist],
            "model_registry": [_view(e).model_dump(mode="json") for e in p.file.model_registry],
            "class_registry_version": p.file.class_policy.registry_version,
            "manifest_hashes": hashes,
        },
        statement=STATEMENT_ACTIVE.format(
            profile_id=p.file.profile_id,
            version=p.file.version,
            allow=allow,
            allow_noun="entry" if allow == 1 else "entries",
            models=models,
            model_noun="entry" if models == 1 else "entries",
        ),
        evidence_ids=evidence_ids,
    )
    return len(hashes)
