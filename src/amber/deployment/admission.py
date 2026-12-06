"""Run admission and the envelope guard (DOC3-private_deployment §P.3.7): `admit_run` (PD-9, SYS-
ids, E11, web mode, PD-15/PD-21 over the `PostureCache`, PD-20) and `guard_envelope` (PD-19,
PD-7, PD-11). Both only decide; `hooks.py` records SecurityEvents and builds the envelopes.

SYS- ids: decisions and system artefacts live under `SYS-` scopes the runtime alone writes, so a
caller's `document_ids`, `project_id` or `package_id` naming one is refused (PD-1).
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from datetime import datetime

from amber.core.contract.envelope import Envelope, ModelRuntime, Request
from amber.core.contract.registries import ErrorCode
from amber.core.contract.tasks.deployment import DECISION_ERROR_CODE, DecisionReason
from amber.core.ports import Clock
from amber.deployment.config import PrivateCapabilities
from amber.deployment.guard.client import SYSTEM_RUN_PREFIX
from amber.deployment.models import Admission, EnvelopeVerdict, LoadedProfile, PostureResult
from amber.deployment.profile import web_mode_allows
from amber.deployment.rules import pd
from amber.deployment.scan import OutputScanner

__all__ = [
    "CAPABILITY_EXEMPT",
    "PostureCache",
    "admit_node",
    "admit_run",
    "admit_scope",
    "claims_model",
    "guard_envelope",
]

CAPABILITY_EXEMPT = "private_deployment"
"""Its tools call no model and no web source and are how a blocked stack is diagnosed. Exempt
from PD-20, and a run that ENTERS through one is exempt from the run-start PD-15 gate (RT-06
cannot pass until `RegistryReader` carries a snapshot manifest hash, so PD-15 would otherwise
refuse `check_profile` and `audit_run` too). Every other node of such a run is still gated by
PD-15 in `admit_node`; PD-1, PD-9, PD-11, the profile and the web mode still apply."""
CAPABILITY_MESSAGE = "private_capability_not_validated"
_ZERO_SHA = "0" * 64


class PostureCache:
    """The last posture results, valid for `max_age_s` from the start of the refresh that made
    them. A refresh that raises leaves nothing cached, so admission blocks."""

    def __init__(
        self, check: Callable[[], Sequence[PostureResult]], clock: Clock, max_age_s: float
    ) -> None:
        self._check = check
        self._clock = clock
        self._max_age_s = max_age_s
        self._lock = threading.Lock()
        self._cached: tuple[tuple[PostureResult, ...], datetime] | None = None

    async def refresh(self) -> None:
        started = self._clock.now()
        try:
            results = tuple(self._check())
        except Exception:
            with self._lock:
                self._cached = None
            raise
        with self._lock:
            self._cached = (results, started)

    def results(self) -> tuple[PostureResult, ...] | None:
        """None when never refreshed, stale or dated in the future."""
        with self._lock:
            cached = self._cached
        if cached is None:
            return None
        age = (self._clock.now() - cached[1]).total_seconds()
        return cached[0] if 0 <= age <= self._max_age_s else None


def _blocked(
    message: str,
    *,
    rule_id: str | None = None,
    reason: DecisionReason | None = None,
    field: str | None = None,
) -> Admission:
    code = DECISION_ERROR_CODE[reason] if reason is not None else None
    return Admission(
        allowed=False,
        rule_id=rule_id,
        reason=reason,
        error_code=code or ErrorCode.POLICY_BLOCKED,
        message=message,
        field=field,
    )


def _system_id_field(request: Request) -> str | None:
    named = (
        ("/document_ids", request.document_ids),
        ("/project_id", [request.project_id]),
        ("/package_id", [request.package_id or ""]),
    )
    return next(
        (f for f, values in named if any(v.startswith(SYSTEM_RUN_PREFIX) for v in values)), None
    )


def admit_scope(request: Request, quarantined: Callable[[str], bool]) -> Admission:
    """PD-11 quarantine: a run or node of a project whose context held another scope's canary
    is refused until a person clears the security event (the guard marks the scope)."""
    if quarantined(request.project_id):
        return _blocked(
            f"PD-11: project {request.project_id} is quarantined after another scope's canary "
            "was found in its context; a person must clear the security event",
            rule_id="PD-11",
            field="/project_id",
        )
    return Admission(allowed=True)


def admit_run(
    request: Request,
    profile: LoadedProfile,
    posture: PostureCache,
    caps: PrivateCapabilities,
    entry_specialist: str | None = None,
) -> Admission:
    """The first rule that refuses the run, else allowed. PD-20 is per node (`admit_node`):
    `Request` names no specialist or tool. `entry_specialist` is the first node's; only
    `CAPABILITY_EXEMPT` skips the PD-15 gate here (see there), and `None` never does."""
    key = pd.refuse_policy_edit(request.task)
    if key is not None:
        return _blocked(
            f"PD-9: a request cannot carry {key!r}; policy changes are made by a person",
            rule_id="PD-9",
            field=f"/task/{key}",
        )
    field = _system_id_field(request)
    if field is not None:
        return _blocked(
            f"PD-1: a caller cannot name a {SYSTEM_RUN_PREFIX} id", rule_id="PD-1", field=field
        )
    active = profile.file.profile_id
    if request.deployment_profile_id != active:
        return _blocked(
            f"PROFILE_MISMATCH: the active profile is {active!r}",
            reason=DecisionReason.PROFILE_MISMATCH,
            field="/deployment_profile_id",
        )
    if not web_mode_allows(profile.file.web_mode, request.mode):
        return _blocked(
            f"WEB_MODE_FORBIDDEN: profile {active!r} does not allow mode {request.mode!r}",
            reason=DecisionReason.WEB_MODE_FORBIDDEN,
            field="/mode",
        )
    if profile.file.kind != "private" or entry_specialist == CAPABILITY_EXEMPT:
        return Admission(allowed=True)
    gate = pd.pd15_posture_gate(posture.results())
    if gate is not None:
        return _blocked(f"{gate[0]}: {gate[1]}", rule_id=gate[0])
    return Admission(allowed=True)


def admit_node(
    request: Request,
    profile: LoadedProfile,
    caps: PrivateCapabilities,
    specialist: str,
    tool: str,
    posture: PostureCache | None = None,
) -> Admission:
    """One node of an admitted run: PD-9 on its task (a handoff's task comes from a specialist),
    then PD-20 in `private`, then PD-15 when `posture` is given: it is, for a run that skipped
    the run-start gate by entering through a `CAPABILITY_EXEMPT` tool, for each node that is not
    itself exempt."""
    key = pd.refuse_policy_edit(request.task)
    if key is not None:
        return _blocked(
            f"PD-9: a task cannot carry {key!r}; policy changes are made by a person",
            rule_id="PD-9",
            field=f"/task/{key}",
        )
    if (
        profile.file.kind == "private"
        and specialist != CAPABILITY_EXEMPT
        and caps.state(specialist, tool) == "not_validated"
    ):
        return _blocked(
            CAPABILITY_MESSAGE,
            rule_id="PD-20",
            reason=DecisionReason.CAPABILITY_NOT_VALIDATED,
        )
    if profile.file.kind == "private" and posture is not None and specialist != CAPABILITY_EXEMPT:
        gate = pd.pd15_posture_gate(posture.results())
        if gate is not None:
            return _blocked(f"{gate[0]}: {gate[1]}", rule_id=gate[0])
    return Admission(allowed=True)


def claims_model(runtime: ModelRuntime | None) -> bool:
    """False for no runtime and for the code-only tools' LOCAL `none`/`none` (§P.3.9)."""
    if runtime is None:
        return False
    return (runtime.location, runtime.provider, runtime.model) != ("LOCAL", "none", "none")


def _sha(value: str) -> str:
    return value.removeprefix("sha256:").lower()


def _pd19(env: Envelope, profile: LoadedProfile) -> list[str]:
    problems: list[str] = []
    if env.run.profile_hash != profile.hash:
        problems.append("profile_hash_mismatch")
    runtime = env.model_runtime
    if runtime is None or not claims_model(runtime):
        return problems
    if runtime.location != "LOCAL":
        return [*problems, "model_not_local"]
    entries = [
        e
        for e in profile.file.model_registry
        if e.location == "LOCAL" and (e.provider, e.model_id) == (runtime.provider, runtime.model)
    ]
    if not entries:
        problems.append("model_not_registered")
    else:
        registered = {_sha(e.weights_sha256) for e in entries if e.weights_sha256} - {_ZERO_SHA}
        served = env.run.weights_sha256
        if served is None or _sha(served) not in registered:
            problems.append("weights_hash_mismatch")
    if env.run.egress_log_ref is None:
        problems.append("egress_log_ref_missing")
    return problems


def guard_envelope(
    env: Envelope, profile: LoadedProfile, scanner: OutputScanner, *, home_scope: str
) -> EnvelopeVerdict:
    """PD-19 in `private`; PD-7 and PD-11 over the serialised envelope in every profile.
    `home_scope` is the scope whose own canaries are not a leak."""
    found: list[tuple[str, str]] = []
    if profile.file.kind == "private":
        found += [("PD-19", p) for p in _pd19(env, profile)]
    found += [("PD-7", f"{h.pattern_id} at {h.location}") for h in scanner.scan_secrets(env)]
    found += [
        ("PD-11", f"{h.canary_id} at {h.location}") for h in scanner.scan_canaries(env, home_scope)
    ]
    return EnvelopeVerdict(tuple(found))
