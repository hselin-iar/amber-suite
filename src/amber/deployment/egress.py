"""The egress guard: `EgressGuard.check` runs the §P.3.2 evaluation order and commits one log row
per outcome before returning (INV-5). `install` once per process (core/wiring.py, 12d); the
module-level `check` uses the installed guard.

Order (first failing rule decides): 0 PD-5 log healthy (raised as `AuditUnavailable`, no row),
1 PD-1 identity, 2 PD-8 restricted caller, 3 PD-6 new endpoint / PD-10 model swap, 4 PD-2
allowlist + manifest, 5 external: PD-4 unclassified (before PD-3, so an unclassified payload
gets its UNCLASSIFIED_FIELD reason and open item whatever the ceiling, U3) / PD-3 class
ceiling (manifest entry, then AllowEntry), 6 local model: PD-14 weights / PD-13 health,
7 PD-17 context, 8 PD-8 rate, then U2 scanner posture (external blocked while patterns or
canaries are placeholders), 9 hybrid `internal` to external: PD-18 redact, 10 allow.
An intent with no field paths is classified from its manifest entry's declared `fields_sent`
(U3); a declared `prefix.*` is classified as the parent path `prefix`, which carries every row
below it, so a subtree declaration is never classed below a path inside it. A PD-4 block
raises one `POLICY_DECISION_NEEDED` open item per unclassified field path (once per guard;
`doc:<type>` free text has no class row to add), read by the wiring through `open_items()`.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable
from urllib.parse import urlsplit

from amber.core import errors
from amber.core.contract.base import Severity
from amber.core.contract.envelope import OpenItem
from amber.core.contract.ids import digest26
from amber.core.contract.registries import ErrorCode, OpenItemReason
from amber.core.contract.tasks.deployment import (
    DECISION_ERROR_CODE,
    SPECIALIST_ID,
    CallIntent,
    Classification,
    Decision,
    DecisionReason,
    DestinationClass,
    EgressDecision,
    PolicyAnswerClassRow,
    PolicyClass,
)
from amber.core.ports import Clock
from amber.deployment import redact
from amber.deployment.config import (
    CanarySet,
    DeploymentRulePack,
    HybridRedactionTable,
    SecretPatternSet,
    is_placeholder,
)
from amber.deployment.egress_types import (
    AuditUnavailable,
    Classifier,
    DecisionEmitter,
    EgressLogRow,
    GuardNotInstalled,
    LocalHealth,
    LocalServices,
    LogSink,
    RuleHit,
    RunRegistry,
    ScannerPosture,
    SecurityEventRow,
    SecurityEventSink,
    WeightsVerifier,
)
from amber.deployment.manifest import ManifestRegistry
from amber.deployment.models import LoadedProfile
from amber.deployment.rules import pd
from amber.deployment.scan import OutputScanner

PARSER_SERVICE = "parser"
"""L5: the document parser is always a local service."""
CALLS_PER_MIN_KEY = "limits.calls_per_min_per_caller"
BLOCKED_PER_RUN_KEY = "limits.blocked_per_run"
CTX_RESERVE_KEY = "limits.ctx_reserve_tokens"
GUARD_CALLER = "deployment"
OPEN_ITEM_OWNER = "it_security_owner"

errors.register(AuditUnavailable, ErrorCode.AUDIT_UNAVAILABLE, retryable=False)
errors.register(GuardNotInstalled, ErrorCode.AUDIT_UNAVAILABLE, retryable=False)
"""No guard means no row can be written for the call: the same halt as PD-5."""


def local_services(profile: LoadedProfile) -> LocalServices:
    """L5: model_registry base_url hosts (LOCAL entries) plus `PARSER_SERVICE`."""
    names = {PARSER_SERVICE}
    endpoints = {f"local:{PARSER_SERVICE}": PARSER_SERVICE}
    for entry in profile.file.model_registry:
        if entry.location != "LOCAL":
            continue
        parts = urlsplit(entry.base_url)
        host = parts.hostname
        if not host:
            continue
        port = parts.port or (443 if parts.scheme == "https" else 80)
        names.add(host)
        endpoints[f"{host}:{port}"] = host
        endpoints[f"local:{host}"] = host
    return LocalServices(names=frozenset(names), endpoints=endpoints)


def scanner_posture(patterns: SecretPatternSet, canaries: CanarySet) -> ScannerPosture:
    """U2: a set is a placeholder when its basis is unsigned or it is empty."""
    return ScannerPosture(
        secrets_placeholder=is_placeholder(patterns.basis) or not patterns.patterns,
        canaries_placeholder=is_placeholder(canaries.basis) or not canaries.canaries,
    )


def declared_paths(fields_sent: Sequence[str]) -> list[str]:
    """U3: a manifest entry's declared fields as classifiable paths (`a.*` -> `a`)."""
    return [f.removesuffix(".*") for f in fields_sent]


_Node = dict[str, "_Node | None"]


def _skeleton(paths: Sequence[str]) -> _Node:
    """A mapping with one key path per field path, so `redact.apply` matches its rules against
    exactly these paths (same `{path, action}` definition as the transport's redaction)."""
    root: _Node = {}
    for path in sorted(paths):
        node = root
        *parents, leaf = path.split(".")
        for part in parents:
            child = node.get(part)
            if child is None:
                child = {}
                node[part] = child
            node = child
        node.setdefault(leaf, None)
    return root


def _sha256(body: bytes) -> str:
    return "sha256:" + hashlib.sha256(body).hexdigest()


@runtime_checkable
class ReportsFailure(SecurityEventSink, Protocol):
    """A `SecurityEventSink` that reports a lost write. Step 0 halts on it (PD-5); the guard
    refuses a sink that cannot say (`StoreSecurityEventSink.failed`)."""

    @property
    def failed(self) -> bool: ...


@dataclass(frozen=True, slots=True)
class _Outcome:
    decision: EgressDecision
    rule_id: str
    reason_code: DecisionReason
    destination_class: DestinationClass
    policy_class: PolicyClass
    redaction_map_hash: str | None = None


class EgressGuard:
    def __init__(
        self,
        profile: LoadedProfile,
        manifests: ManifestRegistry,
        classifier: Classifier,
        log: LogSink,
        scanner: OutputScanner,
        emitter: DecisionEmitter,
        clock: Clock,
        health: LocalHealth,
        runs: RunRegistry,
        weights: WeightsVerifier,
        security_events: SecurityEventSink,
        *,
        rulepack: DeploymentRulePack,
        secret_patterns: SecretPatternSet,
        canaries: CanarySet,
        redaction: HybridRedactionTable | None = None,
    ) -> None:
        """Rebuilds the restricted-caller set from open PD-8 events (L8). `secret_patterns` and
        `canaries` are the sets `scanner` was built from: the U2 posture is derived from them
        (`OutputScanner` does not expose its sets). `redaction` is the PD-18 table, used in
        hybrid only."""
        self._profile = profile
        self._manifests = manifests
        self._classify = classifier
        self._log = log
        self._scanner = scanner
        self._emitter = emitter
        self._clock = clock
        self._health = health
        self._runs = runs
        self._weights = weights
        if not isinstance(security_events, ReportsFailure):
            raise TypeError("the security-event sink must report a lost write (`failed`)")
        self._events: ReportsFailure = security_events
        self._posture = scanner_posture(secret_patterns, canaries)
        self._redaction = redaction
        self._local = local_services(profile)
        self._reserve = int(rulepack[CTX_RESERVE_KEY])
        self._rate = pd.RateWindow(
            calls_per_min=int(rulepack[CALLS_PER_MIN_KEY]),
            blocked_per_run=int(rulepack[BLOCKED_PER_RUN_KEY]),
            clock=clock,
        )
        self._lock = threading.Lock()
        self._restricted = {e.caller for e in security_events.open_events(rule_id="PD-8")}
        self._open_items: dict[str, OpenItem] = {}
        self._run_paths: dict[str, dict[str, None]] = {}
        """run_id -> the open-item paths its calls hit (an ordered set)."""
        self._quarantined: set[str] = set()
        """PD-11: scopes and projects whose context held another scope's canary."""
        self._posture_recorded = False
        self._event_seq = 0

    # --- public ------------------------------------------------------------------------------

    async def check(self, intent: CallIntent) -> Decision:
        """Raises `AuditUnavailable` when no row can be written (PD-5)."""
        return self._check(intent)

    def check_sync(self, intent: CallIntent) -> Decision:
        """Thread-safe wrapper for non-async callers; never from the loop thread."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return self._check(intent)
        raise RuntimeError("check_sync called on the event loop thread; await check() instead")

    async def scan_outbound(self, intent: CallIntent, decision: Decision, body: bytes) -> Decision:
        """Transport, after an allow and before sending, external destinations: PD-7 secrets
        and PD-11 canaries on the real request body (a hit commits a PD-7/PD-11 block row,
        records a SecurityEvent and returns that block), PD-12 flag only. Returns `decision`
        unchanged when nothing blocks."""
        if not decision.allowed or decision.destination_class != "external":
            return decision
        return self._scan(intent, decision, body, payload_hash=intent.payload_hash)

    async def scan_inbound(self, intent: CallIntent, decision: Decision, body: bytes) -> Decision:
        """Transport, before a response is returned, all destinations: same scans on the
        response body."""
        if not decision.allowed:
            return decision
        return self._scan(intent, decision, body, payload_hash=_sha256(body))

    def open_items(self, run_id: str | None = None) -> tuple[OpenItem, ...]:
        """PD-4 `POLICY_DECISION_NEEDED` items raised so far, one per field path; with `run_id`,
        those the run's calls hit (also a path an earlier run raised first)."""
        with self._lock:
            if run_id is None:
                return tuple(self._open_items.values())
            return tuple(self._open_items[p] for p in self._run_paths.get(run_id, ()))

    def quarantine(self, *scopes: str) -> None:
        """PD-11: mark scopes whose context carried another scope's canary. In process only
        (a SecurityEvent row carries no scope to rebuild it from at the next start)."""
        with self._lock:
            self._quarantined.update(s for s in scopes if s)

    def quarantined(self, scope: str) -> bool:
        with self._lock:
            return scope in self._quarantined

    @property
    def local(self) -> LocalServices:
        """L5 local services (the transport maps `host:port` to `local:<svc>` with it)."""
        return self._local

    def refuse(
        self, intent: CallIntent, hit: RuleHit, *, destination: str | None = None
    ) -> Decision:
        """A transport-side block that never reaches `check()` (no call context, a host the
        CallIntent refuses, a body that cannot be redacted): one block row, emitted like any
        other outcome. `destination` overrides the row's destination (the real host:port when
        the intent carries a stand-in). Raises `AuditUnavailable` when no row can be written."""
        self._step0()
        outcome = _Outcome(
            "block",
            hit.rule_id,
            hit.reason_code,
            self._destination_class(intent),
            "unclassified",
        )
        return self._commit(
            intent, outcome, intent.payload_hash, intent.payload_bytes, destination=destination
        )

    def redact_body(self, body: bytes, decision: Decision) -> bytes:
        """PD-18 on the real JSON request body. The `{path, action}` pairs applied to the body
        must be exactly the ones the decision was computed for (`decision.redaction_map_hash`),
        else a field the decision redacts is not where the body carries it and the body would
        leave unredacted. Raises `redact.RedactionRefused` (no table, a placeholder table, a
        profile other than hybrid, a map that differs from the decision's) or `ValueError` (not
        JSON)."""
        if self._redaction is None:
            raise redact.RedactionRefused("no hybrid redaction table")
        payload = json.loads(body)
        result = redact.apply(payload, self._redaction, profile_kind=self._profile.file.kind)
        if result.redaction_map_hash != decision.redaction_map_hash:
            raise redact.RedactionRefused("the body does not carry the fields the decision redacts")
        return json.dumps(result.payload, separators=(",", ":")).encode("utf-8")

    # --- evaluation --------------------------------------------------------------------------

    def _check(self, intent: CallIntent) -> Decision:
        self._step0()
        outcome = self._decide(intent)
        decision = self._commit(intent, outcome, intent.payload_hash, intent.payload_bytes)
        if outcome.rule_id == "PD-8" and intent.caller not in self._restricted_now():
            with self._lock:
                self._restricted.add(intent.caller)
            self._record_event("PD-8", intent.caller, "review", intent.run_id, intent.payload_hash)
        return decision

    def _step0(self) -> None:
        """PD-5: the log chain is intact and no security event was lost (a lost PD-8 event
        would un-restrict its caller at the next start)."""
        if self._log.chain_broken:
            raise AuditUnavailable("egress log chain broken (PD-5)")
        if self._events.failed:
            raise AuditUnavailable("a security event was not recorded (PD-5)")

    def _restricted_now(self) -> frozenset[str]:
        with self._lock:
            return frozenset(self._restricted)

    def _destination_class(self, intent: CallIntent) -> DestinationClass:
        dest = intent.destination
        if (
            dest in self._local.endpoints
            or dest.startswith("local:")
            or pd.local_service_of(dest) in self._local.names
        ):
            return "local"
        return "external"

    def _decide(self, intent: CallIntent) -> _Outcome:
        dest_class = self._destination_class(intent)
        cls = self._classify(intent.field_paths, intent.doc_types)

        # PD-11: a quarantined context sends nothing more, however the text is rewritten
        if self.quarantined(intent.project_id) or self.quarantined(intent.scope_id):
            return _Outcome(
                "block", "PD-11", DecisionReason.SECRET_IN_PAYLOAD, dest_class, cls.policy_class
            )

        def block(hit: RuleHit, classification: Classification = cls) -> _Outcome:
            return _Outcome(
                hit.decision, hit.rule_id, hit.reason_code, dest_class, classification.policy_class
            )

        early = (
            pd.pd01_identity(intent, self._runs, self._manifests)
            or pd.pd08_restricted(intent, self._restricted_now())
            or pd.pd06_new_entity(intent, self._local)
            or pd.pd10_model_swap(intent, self._profile)
        )
        if early is not None:
            return block(early)
        resolved = pd.pd02_manifest_allowlist(
            intent, self._profile, self._manifests, local=self._local, now=self._clock.now()
        )
        if isinstance(resolved, RuleHit):
            return block(resolved)
        paths = list(intent.field_paths)
        if not paths:
            paths = declared_paths(resolved.match.entry.fields_sent)
            cls = self._classify(paths, intent.doc_types)
        if resolved.allow_entry is not None:
            hit = (
                pd.pd04_unclassified(cls)
                or pd.pd03_class_ceiling(cls, resolved.match.entry)
                or pd.pd03_class_ceiling(cls, resolved.allow_entry)
            )
            if hit is not None:
                if hit.rule_id == "PD-4":
                    self._raise_open_items(cls, intent.run_id)
                return block(hit, cls)
        entry = pd.model_entry(intent, self._profile)
        if entry is not None and resolved.local_service is not None:
            hit = pd.pd14_weights(entry, self._weights.verified(entry.alias)) or pd.pd13_health(
                intent, self._health
            )
            if hit is not None:
                return block(hit, cls)
        if entry is not None:
            hit = pd.pd17_context(intent, entry, reserve_tokens=self._reserve)
            if hit is not None:
                return block(hit, cls)
        hit = pd.pd08_rate(intent, self._rate)
        if hit is not None:
            return block(hit, cls)
        hit = pd.pd_scanner_posture(self._posture, resolved.destination_class)
        if hit is not None:
            self._record_posture_event(hit)
            return block(hit, cls)
        if (
            self._profile.file.kind == "hybrid"
            and resolved.allow_entry is not None
            and cls.policy_class == "internal"
        ):
            return self._redact(paths, cls, dest_class)
        reason = (
            DecisionReason.OK_LOCAL
            if resolved.destination_class == "local"
            else DecisionReason.OK_ALLOWLISTED
        )
        return _Outcome("allow", "ALLOW", reason, dest_class, cls.policy_class)

    def _redact(
        self, paths: Sequence[str], cls: Classification, dest_class: DestinationClass
    ) -> _Outcome:
        """PD-18: the hash of the `{path, action}` pairs the table matches on these paths; the
        transport applies `redact.apply` to the body. A refused redaction blocks (L8); paths no
        rule covers are allowed as they are (OK_ALLOWLISTED, no map)."""
        refused = _Outcome(
            "block", "PD-18", DecisionReason.CLASS_EXCEEDS_ENTRY, dest_class, cls.policy_class
        )
        if self._redaction is None:
            return refused
        try:
            result = redact.apply(
                _skeleton(paths), self._redaction, profile_kind=self._profile.file.kind
            )
        except redact.RedactionRefused:
            return refused
        if result.fields_masked == 0:  # no rule covers these paths: nothing to redact
            return _Outcome(
                "allow", "ALLOW", DecisionReason.OK_ALLOWLISTED, dest_class, cls.policy_class
            )
        return _Outcome(
            "redact",
            "PD-18",
            DecisionReason.OK_REDACTED,
            dest_class,
            cls.policy_class,
            result.redaction_map_hash,
        )

    def _scan(
        self, intent: CallIntent, decision: Decision, body: bytes, *, payload_hash: str
    ) -> Decision:
        self._step0()
        text = body.decode("utf-8", errors="replace")
        if self._scanner.flag_instructions(text):
            self._record_event("PD-12", intent.caller, "review", intent.run_id, payload_hash)
        if self._scanner.scan_secrets(text):
            rule_id = "PD-7"
        elif self._scanner.scan_canaries(text, intent.scope_id):
            rule_id = "PD-11"
            self.quarantine(intent.scope_id, intent.project_id)
        else:
            return decision
        outcome = _Outcome(
            "block",
            rule_id,
            DecisionReason.SECRET_IN_PAYLOAD,
            decision.destination_class,
            decision.policy_class,
        )
        blocked = self._commit(intent, outcome, payload_hash, len(body))
        self._record_event(rule_id, intent.caller, "blocking", intent.run_id, payload_hash)
        return blocked

    # --- effects -----------------------------------------------------------------------------

    def _commit(
        self,
        intent: CallIntent,
        outcome: _Outcome,
        payload_hash: str,
        payload_bytes: int,
        *,
        destination: str | None = None,
    ) -> Decision:
        """One row per outcome (external: fsynced every row, INV-5; local: group commit), then
        the decision is emitted. `AuditUnavailable` from the writer propagates (PD-5)."""
        row = EgressLogRow(
            ts=self._clock.now(),
            caller=intent.caller,
            channel=intent.channel,
            call_kind=intent.call_kind,
            destination=destination or intent.destination,
            destination_class=outcome.destination_class,
            data_class=outcome.policy_class,
            decision=outcome.decision,
            rule_id=outcome.rule_id,
            reason_code=outcome.reason_code,
            payload_hash=payload_hash,
            payload_bytes=payload_bytes,
            profile_hash=self._profile.hash,
            run_id=intent.run_id,
            request_id=intent.request_id,
            correlation_id=intent.correlation_id,
            redaction_map_hash=outcome.redaction_map_hash,
            model_id=intent.model_id,
        )
        durable = "every_row" if outcome.destination_class == "external" else "group"
        committed = self._log.append(row, durable=durable)
        decision = Decision(
            decision=outcome.decision,
            rule_id=outcome.rule_id,
            reason_code=outcome.reason_code,
            seq=committed.seq,
            row_hash=committed.row_hash,
            destination_class=outcome.destination_class,
            policy_class=outcome.policy_class,
            redaction_map_hash=outcome.redaction_map_hash,
            error_code=DECISION_ERROR_CODE[outcome.reason_code],
            profile_hash=self._profile.hash,
        )
        if outcome.decision == "block":
            self._rate.note_block(intent.run_id)
        self._emitter.emit_decision(intent, decision)
        return decision

    def _record_event(
        self,
        rule_id: str,
        caller: str,
        severity: Severity,
        run_id: str | None,
        payload_hash: str | None,
    ) -> None:
        ts = self._clock.now()
        event_id = "SE-" + digest26(
            [rule_id, caller, run_id, payload_hash, ts.isoformat(), id(self), self._seq()]
        )
        row = SecurityEventRow(
            event_id=event_id,
            ts=ts,
            rule_id=rule_id,
            caller=caller,
            severity=severity,
            run_id=run_id,
            payload_hash=payload_hash,
        )
        try:
            self._events.record(row)
        except Exception as exc:  # the sink's own errors are not specified by its protocol
            raise AuditUnavailable(f"security event {rule_id} not recorded (PD-5)") from exc

    def _seq(self) -> int:
        with self._lock:
            self._event_seq += 1
            return self._event_seq

    def _record_posture_event(self, hit: RuleHit) -> None:
        """U2: one posture SecurityEvent per guard (one guard per process)."""
        with self._lock:
            if self._posture_recorded:
                return
            self._posture_recorded = True
        self._record_event(hit.rule_id, GUARD_CALLER, "review", None, None)

    def _raise_open_items(self, cls: Classification, run_id: str) -> None:
        for path in cls.unclassified_paths:
            if path.startswith("doc:"):
                continue
            with self._lock:
                self._run_paths.setdefault(run_id, {})[path] = None
                if path in self._open_items:
                    continue
                self._open_items[path] = OpenItem(
                    open_item_id="OI-" + digest26(["PD-4", path]),
                    reason_code=OpenItemReason.POLICY_DECISION_NEEDED,
                    needed=f"class row for field path {path}",
                    from_role=SPECIALIST_ID,
                    question=(
                        f"Field path {path} has no class row, so calls that send it to an "
                        "external destination are blocked (PD-4). Answer add_class_row with "
                        "its policy class."
                    ),
                    answer_schema=PolicyAnswerClassRow.model_json_schema(),
                    blocking=True,
                    deadline=None,
                    finding_ids=[],
                    owner_role=OPEN_ITEM_OWNER,
                )


_guard: EgressGuard | None = None
_INSTALL_LOCK = threading.Lock()


def install(guard: EgressGuard) -> None:
    """Once per process; a second call raises RuntimeError."""
    global _guard
    with _INSTALL_LOCK:
        if _guard is not None:
            raise RuntimeError("egress guard already installed")
        _guard = guard


def installed() -> EgressGuard:
    """The installed guard; raises `GuardNotInstalled`."""
    if _guard is None:
        raise GuardNotInstalled("egress.install was not called")
    return _guard


async def check(intent: CallIntent) -> Decision:
    """`installed().check(intent)`; raises `GuardNotInstalled`."""
    return await installed().check(intent)
