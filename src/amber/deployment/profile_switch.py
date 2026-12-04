"""Host-confirmed profile switch (PD-22; DOC3-private_deployment §P.3.7).

`validate_switch` decides; `record_switch` appends the `HumanDecision(policy_change,
switch_profile)` under `SYS-deployment` and only then writes `switch_request.json` (decision id,
target, hash) atomically for the host script. Nothing is switched in this process.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from amber.core.contract.decisions import HumanDecision
from amber.core.contract.ids import digest26
from amber.core.contract.registries import DecisionKind
from amber.core.contract.tasks.deployment import PolicyChangePayload
from amber.core.store.engine import Store
from amber.core.store.repos.results import DecisionRepo
from amber.core.store.scope import ScopeGuard
from amber.deployment.models import CheckResult, ProfileInvalidError, SwitchVerdict
from amber.deployment.profile import DecisionSource, load_profile
from amber.deployment.runtime import DEPLOYMENT_SCOPE

__all__ = [
    "REQUESTS_DIR",
    "REQUEST_FILE",
    "ProfileRegistry",
    "known_profiles",
    "record_switch",
    "static_check",
    "validate_switch",
]

REQUESTS_DIR = Path("/var/amber/requests")
"""The api container's read-write mount (`deploy/private.yml`)."""
REQUEST_FILE = "switch_request.json"
_HUMAN = "human:"


@dataclass(frozen=True)
class ProfileRegistry:
    active_kind: str
    known: frozenset[str]
    """Profile ids with a `config/profiles/<id>.yaml`."""


def known_profiles(config_root: Path) -> frozenset[str]:
    return frozenset(p.stem for p in (config_root / "profiles").glob("*.yaml"))


def static_check(
    config_root: Path, decisions: DecisionSource, now: Callable[[], datetime]
) -> Callable[[str], CheckResult]:
    """The check of a profile that is not running: it loads (static invariants) and every
    `decision_ref` resolves (RT-01). Its posture cannot be observed before the restart."""

    def check(target: str) -> CheckResult:
        path = config_root / "profiles" / f"{target}.yaml"
        try:
            loaded = load_profile(path, decisions, now=now(), config_dir=config_root)
        except ProfileInvalidError as exc:
            return CheckResult(False, None, str(exc))
        except (OSError, ValueError) as exc:
            return CheckResult(False, None, f"profile unreadable ({type(exc).__name__})")
        if not loaded.decision_refs_resolved:
            return CheckResult(False, loaded.hash, "unresolved decision refs (RT-01)")
        return CheckResult(True, loaded.hash, "ok")

    return check


def validate_switch(
    target: str,
    typed_confirmation: str | None,
    actor: str,
    profiles: ProfileRegistry,
    check: Callable[[str], CheckResult],
) -> SwitchVerdict:
    """Accepted only for a named human, a known target whose check is green and, when leaving
    `private`, the typed words `SWITCH <target>`."""

    def refuse(reason: str) -> SwitchVerdict:
        return SwitchVerdict(accepted=False, reason=reason)

    if not actor.startswith(_HUMAN) or not actor.removeprefix(_HUMAN).strip():
        return refuse("switching the profile needs a named human")
    if target not in profiles.known:
        return refuse("unknown profile")
    leaving = profiles.active_kind == "private" and target != "private"
    if leaving and typed_confirmation != f"SWITCH {target}":
        return refuse(f"leaving the private profile needs the typed words 'SWITCH {target}'")
    result = check(target)
    if not result.green or result.profile_hash is None:
        return refuse(f"the check of {target} is not green: {result.detail}")
    return SwitchVerdict(
        accepted=True, reason="ok", target=target, profile_hash=result.profile_hash
    )


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".switch-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
            os.chmod(temp, 0o644)  # the host script runs as another user
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


async def record_switch(
    verdict: SwitchVerdict, *, actor: str, now: datetime, store: Store, requests_dir: Path
) -> tuple[str | None, str | None]:
    """(decision id, None) once the decision and the request file are written, else
    (None, refusal). The file is never written without the decision."""
    target, profile_hash = verdict.target, verdict.profile_hash
    if not verdict.accepted or target is None or profile_hash is None:
        raise ValueError("record_switch needs an accepted verdict")
    decision_id = "DEC-" + digest26(["switch_profile", target, profile_hash, actor, str(now)])
    payload = PolicyChangePayload.model_validate(
        {
            "change_kind": "switch_profile",
            "subject_id": target,
            "approve": True,
            "reason": "switch_profile control",
            "target_profile_id": target,
            "new_profile_hash": profile_hash,
        }
    )
    decision = HumanDecision(
        decision_id=decision_id,
        kind=DecisionKind.POLICY_CHANGE,
        subject_ref=target,
        subject_hash=profile_hash,
        decided_by=actor,
        decided_at=now,
        decision=payload.model_dump(mode="json"),
        reasons=[],
    )
    guard = ScopeGuard(scope_ids=frozenset({DEPLOYMENT_SCOPE}), price_view=False)
    try:
        await DecisionRepo(store).append(guard, DEPLOYMENT_SCOPE, decision)
    except Exception as exc:  # surfaced as the control's refusal
        return None, f"decision not recorded ({type(exc).__name__})"
    request = {
        "decision_id": decision_id,
        "target_profile_id": target,
        "new_profile_hash": profile_hash,
    }
    try:
        _write_atomic(requests_dir / REQUEST_FILE, json.dumps(request, sort_keys=True))
    except OSError as exc:
        return None, f"decision {decision_id} recorded, request file not written ({exc.strerror})"
    return decision_id, None
