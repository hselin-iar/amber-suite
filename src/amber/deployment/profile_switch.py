"""Host-confirmed profile switch (PD-22; DOC3-private_deployment §P.3.7).

`validate_switch` decides; `record_switch` appends the `HumanDecision(policy_change,
switch_profile)` under `SYS-deployment` and only then writes `switch_request.json` (decision id,
target, hash) atomically for the host script. Nothing is switched in this process.

`verify_switch` is the host side's decision (`amber-deploy verify-switch`, called by
`deploy/host/switch-profile.*`): it re-reads the request file and the decision, read only, and
refuses anything that is not a fresh, unsuperseded switch to the target's current hash.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import cast

from pydantic import ValidationError
from sqlalchemy import select

from amber.core.contract.base import StrictModel
from amber.core.contract.decisions import HumanDecision
from amber.core.contract.ids import digest26
from amber.core.contract.registries import DecisionKind
from amber.core.contract.tasks.deployment import PolicyChangePayload, ProfileId, Sha256
from amber.core.store import schema as t
from amber.core.store.engine import Store
from amber.core.store.repos.results import DecisionRepo
from amber.core.store.scope import ScopeGuard
from amber.deployment.models import CheckResult, ProfileInvalidError, SwitchVerdict
from amber.deployment.profile import DecisionSource, load_profile
from amber.deployment.runtime import DEPLOYMENT_SCOPE

__all__ = [
    "REQUESTS_DIR",
    "REQUEST_FILE",
    "SWITCH_MAX_AGE_KEY",
    "ProfileRegistry",
    "SwitchRequest",
    "SwitchRequestInvalid",
    "known_profiles",
    "newer_switches",
    "read_switch_request",
    "record_switch",
    "static_check",
    "validate_switch",
    "verify_switch",
]

REQUESTS_DIR = Path("/var/amber/requests")
"""The api container's read-write mount (`deploy/private.yml`)."""
REQUEST_FILE = "switch_request.json"
_HUMAN = "human:"
SWITCH_MAX_AGE_KEY = "limits.switch_decision_max_age_s"
"""Rule pack key: how old a switch decision may be when the host acts on it (§P.3.7)."""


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


# --- host side: verify a request before the restart ---------------------------------------------


class SwitchRequest(StrictModel):
    """`switch_request.json` as `record_switch` writes it."""

    decision_id: str
    target_profile_id: ProfileId
    new_profile_hash: Sha256


class SwitchRequestInvalid(ValueError):
    """The request file is missing, unreadable or not a `SwitchRequest`."""


def read_switch_request(path: Path) -> SwitchRequest:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SwitchRequestInvalid(f"request file not readable ({exc.strerror})") from exc
    try:
        return SwitchRequest.model_validate_json(text)
    except ValidationError as exc:
        raise SwitchRequestInvalid("request file is malformed") from exc


def newer_switches(store: Store, decision: HumanDecision) -> list[str]:
    """Ids of the other `switch_profile` decisions under `SYS-deployment` dated at or after
    `decision` (read only). Any one supersedes it: an older request file is never replayed."""
    query = select(t.human_decision.c.decision_id, t.human_decision.c.decision).where(
        t.human_decision.c.scope_id == DEPLOYMENT_SCOPE,
        t.human_decision.c.kind == DecisionKind.POLICY_CHANGE.value,
        t.human_decision.c.decided_at >= decision.decided_at,
        t.human_decision.c.decision_id != decision.decision_id,
    )
    with store.read() as conn:
        rows = conn.execute(query).all()
    return sorted(str(row.decision_id) for row in rows if _is_switch(row.decision))


def _is_switch(decision: object) -> bool:
    if not isinstance(decision, dict):
        return False
    return cast("dict[str, object]", decision).get("change_kind") == "switch_profile"


def verify_switch(
    request: SwitchRequest,
    decision: HumanDecision | None,
    *,
    newer: Callable[[HumanDecision], list[str]],
    check: Callable[[str], CheckResult],
    now: datetime,
    max_age: timedelta,
) -> str | None:
    """None when the host may switch to `request.target_profile_id`, else why not. Refused: no
    decision; not a `policy_change` `switch_profile` approval by a named human; a target or
    hash that differs from the request; dated in the future or older than `max_age`; superseded
    by a newer switch decision; a target whose check is not green or whose current hash is not
    the one the decision names."""
    if decision is None:
        return f"decision {request.decision_id} not found"
    if decision.kind != DecisionKind.POLICY_CHANGE:
        return "the decision is not a policy_change"
    if (
        not decision.decided_by.startswith(_HUMAN)
        or not decision.decided_by.removeprefix(_HUMAN).strip()
    ):
        return "the decision was not made by a named human"
    try:
        payload = PolicyChangePayload.model_validate(decision.decision)
    except ValidationError:
        return "the decision payload is not a policy change"
    if payload.change_kind != "switch_profile" or not payload.approve:
        return "the decision is not an affirmed switch_profile"
    target, decided_hash = request.target_profile_id, request.new_profile_hash
    if payload.target_profile_id != target or decision.subject_ref != target:
        return "the decision is for another target profile"
    if payload.new_profile_hash != decided_hash or decision.subject_hash != decided_hash:
        return "the decision names another profile hash"
    if decision.decided_at > now:
        return "the decision is dated in the future"
    if now - decision.decided_at > max_age:
        return f"the decision is older than {int(max_age.total_seconds())} s"
    superseding = newer(decision)
    if superseding:
        return f"the decision is superseded by {superseding[0]}"
    result = check(target)
    if result.profile_hash is not None and result.profile_hash != decided_hash:
        return f"the current hash of {target} differs from the decided hash"
    if not result.green or result.profile_hash is None:
        return f"the check of {target} is not green: {result.detail}"
    return None
