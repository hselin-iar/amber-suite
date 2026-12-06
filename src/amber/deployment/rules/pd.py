"""Per-call PD rules run by `egress.EgressGuard.check` (DOC3-private_deployment §P.3.3).

Each rule returns None when it passes, else the `RuleHit` that decides the call. PD-5 lives in
the EgressLog writer, PD-7/PD-11/PD-12 content scans in the transport (`EgressGuard.scan_*`),
PD-18 in `redact.apply`. PD-9 and PD-15/PD-21 (admission) are here; PD-19 and PD-20 admission
are in `admission.py`, PD-22 in `profile_switch.py`; PD-23 is built in 12e.
"""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal, cast

from amber.core.contract.tasks.deployment import (
    AllowEntry,
    AllowKind,
    CallIntent,
    CallKind,
    Classification,
    DecisionReason,
    DestinationClass,
    EntryClass,
    ManifestEntry,
    ModelEntry,
)
from amber.core.ports import Clock
from amber.deployment.config import DeploymentRulePack
from amber.deployment.egress_types import (
    LocalHealth,
    LocalServices,
    RuleHit,
    RunRegistry,
    ScannerPosture,
)
from amber.deployment.manifest import ManifestRegistry
from amber.deployment.models import LoadedProfile, ManifestMatch, PostureResult

RuleLayer = Literal["check", "transport", "admission", "coordinator", "core.llm", "compare", "ci"]

PRIVATE_REPAIRS_KEY = "limits.private_repairs"
RATE_WINDOW = timedelta(seconds=60)
CEILING_ORDER: dict[str, int] = {"public": 0, "internal": 1, "confidential": 2, "unclassified": 2}
"""PD-3: `unclassified` counts as confidential."""
ALLOW_KIND_FOR_CALL: dict[CallKind, AllowKind] = {
    "model": "model",
    "fetch": "fetch",
    "search": "search",
    "registry": "registry_api",
    "ocr": "ocr",
}
"""PD-2: the AllowEntry kind that can serve a CallKind; `socket` and `other` match nothing."""


@dataclass(frozen=True, slots=True)
class RuleMeta:
    rule_id: str
    function: str
    """Function name as in the §P.3.3 table."""
    layer: RuleLayer
    built_in: Literal["12b", "12d", "12e"]


_RULES: tuple[RuleMeta, ...] = (
    RuleMeta("PD-1", "pd01_identity", "check", "12b"),
    RuleMeta("PD-2", "pd02_manifest_allowlist", "check", "12b"),
    RuleMeta("PD-3", "pd03_class_ceiling", "check", "12b"),
    RuleMeta("PD-4", "pd04_unclassified", "check", "12b"),
    RuleMeta("PD-5", "ChainWriter.append", "check", "12b"),
    RuleMeta("PD-6", "pd06_new_entity", "check", "12b"),
    RuleMeta("PD-7", "OutputScanner.scan_secrets", "transport", "12b"),
    RuleMeta("PD-8", "pd08_rate", "check", "12b"),
    RuleMeta("PD-9", "refuse_policy_edit", "admission", "12d"),
    RuleMeta("PD-10", "pd10_model_swap", "check", "12b"),
    RuleMeta("PD-11", "OutputScanner.scan_canaries", "transport", "12b"),
    RuleMeta("PD-12", "OutputScanner.flag_instructions", "transport", "12b"),
    RuleMeta("PD-13", "pd13_health", "check", "12b"),
    RuleMeta("PD-14", "pd14_weights", "check", "12b"),
    RuleMeta("PD-15", "pd15_posture_gate", "admission", "12d"),
    RuleMeta("PD-16", "pd16_schema_repair_budget", "core.llm", "12b"),
    RuleMeta("PD-17", "pd17_context", "check", "12b"),
    RuleMeta("PD-18", "redact.apply", "check", "12b"),
    RuleMeta("PD-19", "guard_envelope", "coordinator", "12d"),
    RuleMeta("PD-20", "compare.tolerances.pd20", "compare", "12e"),
    RuleMeta("PD-21", "posture.runner", "admission", "12d"),
    RuleMeta("PD-22", "profile_switch.validate_switch", "admission", "12d"),
    RuleMeta("PD-23", "RT-09", "ci", "12e"),
)


def rule_table() -> dict[str, RuleMeta]:
    """PD-1..PD-23 metadata (L9)."""
    return {meta.rule_id: meta for meta in _RULES}


@dataclass(frozen=True, slots=True)
class Resolution:
    """PD-2 passed: where the call goes and which manifest entry permits it."""

    destination_class: DestinationClass
    allow_entry: AllowEntry | None
    """The external AllowEntry; None for a local destination."""
    local_service: str | None
    """Compose service name for a local destination; None for external."""
    match: ManifestMatch


class RateWindow:
    """PD-8 counters: calls per caller in the last 60 s (injected clock) and blocks per run.
    Thread-safe (check_sync)."""

    def __init__(self, *, calls_per_min: int, blocked_per_run: int, clock: Clock) -> None:
        self.calls_per_min = calls_per_min
        self.blocked_per_run = blocked_per_run
        self._clock = clock
        self._lock = threading.Lock()
        self._calls: dict[str, deque[datetime]] = {}
        self._blocks: dict[str, int] = {}

    def note_call(self, caller: str) -> int:
        """Record a call; return the caller's calls in the last 60 s, this one included."""
        now = self._clock.now()
        with self._lock:
            calls = self._calls.setdefault(caller, deque())
            while calls and now - calls[0] >= RATE_WINDOW:
                calls.popleft()
            calls.append(now)
            return len(calls)

    def note_block(self, run_id: str) -> None:
        with self._lock:
            self._blocks[run_id] = self._blocks.get(run_id, 0) + 1

    def blocked(self, run_id: str) -> int:
        with self._lock:
            return self._blocks.get(run_id, 0)


def _hit(rule_id: str, reason: DecisionReason) -> RuleHit:
    return RuleHit(rule_id=rule_id, reason_code=reason)


def local_service_of(destination: str) -> str:
    """`local:<svc>` -> svc; `host:port` -> host."""
    if destination.startswith("local:"):
        return destination.removeprefix("local:")
    return destination.rpartition(":")[0]


def model_entry(intent: CallIntent, profile: LoadedProfile) -> ModelEntry | None:
    """The registry entry of the intent's role alias."""
    if intent.role_alias is None:
        return None
    for entry in profile.file.model_registry:
        if entry.alias == intent.role_alias:
            return entry
    return None


def pd01_identity(
    intent: CallIntent, runs: RunRegistry, registry: ManifestRegistry
) -> RuleHit | None:
    """CALLER_UNKNOWN (no manifest for the caller) / NO_CALL_CONTEXT (run unknown or inactive) /
    PROJECT_MISMATCH."""
    if intent.caller not in registry.manifests:
        return _hit("PD-1", DecisionReason.CALLER_UNKNOWN)
    run = runs.get(intent.run_id)
    if run is None:
        return _hit("PD-1", DecisionReason.NO_CALL_CONTEXT)
    if run.project_id != intent.project_id:
        return _hit("PD-1", DecisionReason.PROJECT_MISMATCH)
    if not run.active:
        return _hit("PD-1", DecisionReason.NO_CALL_CONTEXT)
    return None


def _entry_serves(entry: AllowEntry, intent: CallIntent) -> bool:
    if f"{entry.host}:{entry.port}" != intent.destination:
        return False
    if ALLOW_KIND_FOR_CALL.get(intent.call_kind) != entry.kind:
        return False
    if entry.path_prefix is None:
        return True
    return intent.path is not None and intent.path.startswith(entry.path_prefix)


def pd02_manifest_allowlist(
    intent: CallIntent,
    profile: LoadedProfile,
    manifests: ManifestRegistry,
    *,
    local: LocalServices,
    now: datetime,
) -> RuleHit | Resolution:
    """NOT_ON_ALLOWLIST / ENTRY_EXPIRED / NOT_IN_MANIFEST; AllowEntry.kind `registry_api` maps
    to CallKind `registry`."""
    service = local.endpoints.get(intent.destination)
    if service is not None:
        match = manifests.permits(intent, destination_ref=f"local:{service}")
        if match is None:
            return _hit("PD-2", DecisionReason.NOT_IN_MANIFEST)
        return Resolution("local", None, service, match)
    serving = [e for e in profile.file.allowlist if _entry_serves(e, intent)]
    live = [
        e
        for e in serving
        if e in profile.effective_allowlist and (e.expires_at is None or e.expires_at > now)
    ]
    if not live:
        if serving:
            return _hit("PD-2", DecisionReason.ENTRY_EXPIRED)
        return _hit("PD-2", DecisionReason.NOT_ON_ALLOWLIST)
    for entry in live:
        match = manifests.permits(intent, destination_ref=entry.entry_id)
        if match is not None:
            return Resolution("external", entry, None, match)
    return _hit("PD-2", DecisionReason.NOT_IN_MANIFEST)


def pd03_class_ceiling(cls: Classification, entry: AllowEntry | ManifestEntry) -> RuleHit | None:
    """CLASS_EXCEEDS_ENTRY; `unclassified` counts as confidential."""
    ceiling: EntryClass = entry.max_class
    if CEILING_ORDER[cls.policy_class] > CEILING_ORDER[ceiling]:
        return _hit("PD-3", DecisionReason.CLASS_EXCEEDS_ENTRY)
    return None


def pd04_unclassified(cls: Classification) -> RuleHit | None:
    """UNCLASSIFIED_FIELD for an external destination."""
    if cls.policy_class == "unclassified":
        return _hit("PD-4", DecisionReason.UNCLASSIFIED_FIELD)
    return None


def pd06_new_entity(intent: CallIntent, registry: LocalServices) -> RuleHit | None:
    """NEW_ENDPOINT: a local destination not in the local registry."""
    if intent.destination in registry.endpoints:
        return None
    if intent.destination.startswith("local:") or (
        local_service_of(intent.destination) in registry.names
    ):
        return _hit("PD-6", DecisionReason.NEW_ENDPOINT)
    return None


def pd08_restricted(intent: CallIntent, restricted: frozenset[str]) -> RuleHit | None:
    """Step 2: CALLER_RESTRICTED while the caller has an open PD-8 SecurityEvent."""
    if intent.caller in restricted:
        return _hit("PD-8", DecisionReason.CALLER_RESTRICTED)
    return None


def pd08_rate(intent: CallIntent, window: RateWindow) -> RuleHit | None:
    """Step 8: CALLER_RESTRICTED past calls/min per caller or blocks per run."""
    calls = window.note_call(intent.caller)
    if calls > window.calls_per_min or window.blocked(intent.run_id) > window.blocked_per_run:
        return _hit("PD-8", DecisionReason.CALLER_RESTRICTED)
    return None


def pd10_model_swap(intent: CallIntent, profile: LoadedProfile) -> RuleHit | None:
    """MODEL_NOT_REGISTERED: model_id is not the registry's model for the role alias."""
    if intent.call_kind != "model":
        return None
    entry = model_entry(intent, profile)
    if entry is None or intent.model_id != entry.model_id:
        return _hit("PD-10", DecisionReason.MODEL_NOT_REGISTERED)
    return None


def pd13_health(intent: CallIntent, health: LocalHealth) -> RuleHit | None:
    """MODEL_UNHEALTHY unless the local service's cached health is ok."""
    if health.healthy(local_service_of(intent.destination)):
        return None
    return _hit("PD-13", DecisionReason.MODEL_UNHEALTHY)


def pd14_weights(entry: ModelEntry, verified: bool) -> RuleHit | None:
    """WEIGHTS_HASH_MISMATCH."""
    if entry.location == "LOCAL" and not verified:
        return _hit("PD-14", DecisionReason.WEIGHTS_HASH_MISMATCH)
    return None


POLICY_KEYS = frozenset({"allowlist", "model_registry", "class_registry", "manifest", "profile"})
"""PD-9: keys no request or control may carry (no registered task model has one)."""
PD21_CHECKS = frozenset({"RT-04", "RT-09", "RT-11", "RT-12"})


def refuse_policy_edit(payload: object) -> str | None:
    """PD-9: the first policy key anywhere in a task or a control's args, else None."""
    if isinstance(payload, Mapping):
        for key, value in cast("Mapping[Any, Any]", payload).items():
            found = str(key) if key in POLICY_KEYS else refuse_policy_edit(value)
            if found is not None:
                return found
    elif isinstance(payload, (list, tuple)):
        for item in cast("Sequence[Any]", payload):
            found = refuse_policy_edit(item)
            if found is not None:
                return found
    return None


def pd15_posture_gate(results: Sequence[PostureResult] | None) -> tuple[str, str] | None:
    """(rule_id, detail) that blocks a private run start: PD-15 for missing or stale results or
    a failed check, PD-21 when only the RT-04/09/11/12 checks failed."""
    if not results:
        return "PD-15", "posture results missing or stale"
    failed = [r.check_id for r in results if r.result == "fail"]
    if not failed:
        return None
    rule_id = "PD-21" if set(failed) <= PD21_CHECKS else "PD-15"
    return rule_id, "posture failed: " + ", ".join(failed)


def pd16_schema_repair_budget(rulepack: DeploymentRulePack) -> int:
    """`limits.private_repairs` (Config, consumed by core/llm two_step)."""
    return int(rulepack[PRIVATE_REPAIRS_KEY])


def pd17_context(intent: CallIntent, entry: ModelEntry, *, reserve_tokens: int) -> RuleHit | None:
    """CONTEXT_LIMIT when prompt_tokens_est + max_output_tokens > ctx_tokens - reserve."""
    needed = (intent.prompt_tokens_est or 0) + (intent.max_output_tokens or 0)
    if needed > entry.ctx_tokens - reserve_tokens:
        return _hit("PD-17", DecisionReason.CONTEXT_LIMIT)
    return None


def pd_scanner_posture(
    posture: ScannerPosture, destination_class: DestinationClass
) -> RuleHit | None:
    """U2: block every external destination while secret patterns (PD-7) or canaries (PD-11)
    are placeholders or empty; local destinations pass. Reason SECRET_IN_PAYLOAD (the only
    DecisionReason for PD-7/PD-11; no contract member added)."""
    if destination_class != "external" or not posture.fail_closed:
        return None
    rule_id = "PD-7" if posture.secrets_placeholder else "PD-11"
    return _hit(rule_id, DecisionReason.SECRET_IN_PAYLOAD)
