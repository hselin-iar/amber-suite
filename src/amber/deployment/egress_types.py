"""Internal types shared by the egress guard, the EgressLog writer and the transport
(DOC3-private_deployment §P.3.2-§P.3.4). Not contract types: nothing outside `amber.deployment`
builds them, except `EgressBlocked`, which callers catch (re-exported from `guard.client` and
`amber.deployment`)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

from amber.core.contract.base import Severity
from amber.core.contract.tasks.deployment import (
    CallChannel,
    CallerId,
    CallIntent,
    CallKind,
    Classification,
    Decision,
    DecisionReason,
    DestinationClass,
    EgressDecision,
    PolicyClass,
)

Durability = Literal["every_row", "group"]
"""`every_row` fsyncs before returning (always for external rows, INV-5); `group` fsyncs at most
every `log.local_fsync_interval_ms` (local rows)."""


# --- EgressLog (§P.3.4) -----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class EgressLogRow:
    """One row before the writer assigns `seq`, `prev_hash` and `row_hash`. No text field
    (INV-6)."""

    ts: datetime
    caller: CallerId
    """A `socket` row outside any `call_context` uses "deployment" (the guard itself)."""
    channel: CallChannel
    call_kind: CallKind
    destination: str
    """host:port or local:<svc>."""
    destination_class: DestinationClass
    data_class: PolicyClass
    """The PolicyClass string (§P.3.4)."""
    decision: EgressDecision
    rule_id: str
    """"PD-n" or "ALLOW"."""
    reason_code: DecisionReason
    payload_hash: str
    payload_bytes: int
    profile_hash: str
    run_id: str | None = None
    request_id: str | None = None
    correlation_id: str | None = None
    redaction_map_hash: str | None = None
    model_id: str | None = None
    latency_ms: int | None = None


@dataclass(frozen=True, slots=True)
class Committed:
    """What `ChainWriter.append` committed: the row is in the JSONL mirror (fsynced for
    `every_row`) and its DB insert is enqueued in the same order."""

    seq: int
    prev_hash: str
    row_hash: str


ChainIssueKind = Literal[
    "seq_gap",
    "prev_hash_mismatch",
    "row_hash_mismatch",
    "mirror_mismatch",
    "mirror_missing",
    "db_behind",
]
"""`mirror_mismatch`: a DB row differs from its mirror line (hand-edited row); `mirror_missing`:
a DB row has no mirror line; `db_behind`: the mirror holds rows past the DB's last seq (crash
between commit and insert, L7; no auto-replay)."""


@dataclass(frozen=True, slots=True)
class ChainIssue:
    seq: int
    kind: ChainIssueKind


@dataclass(frozen=True, slots=True)
class ChainReport:
    """`ChainWriter.verify_chain(first_seq, last_seq)` result (§P.3.6 step 2)."""

    first_seq: int
    last_seq: int
    rows_checked: int
    issues: tuple[ChainIssue, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.issues


class LogSink(Protocol):
    """What the guard and the socket hook need from the EgressLog writer (`ChainWriter`; tests
    use a fake)."""

    @property
    def chain_broken(self) -> bool:
        """True after any mirror or DB write error; every later `check()` is PD-5."""
        ...

    def append(self, row: EgressLogRow, *, durable: Durability) -> Committed:
        """Sync, thread-safe; raises `AuditUnavailable` when the chain is broken or the write
        fails (and sets `chain_broken`)."""
        ...

    async def flush(self) -> None: ...


# --- SecurityEvent (DOC2-private_deployment §S.6; PD-7/8/11/12) ------------------------------

SecurityEventState = Literal["open", "cleared"]


@dataclass(frozen=True, slots=True)
class SecurityEventRow:
    event_id: str
    ts: datetime
    rule_id: str
    """"PD-7" | "PD-8" | "PD-11" | "PD-12" (U2 posture events use the PD-7/PD-11 id)."""
    caller: str
    severity: Severity
    run_id: str | None = None
    payload_hash: str | None = None
    state: SecurityEventState = "open"
    cleared_by: str | None = None
    cleared_at: datetime | None = None


class SecurityEventSink(Protocol):
    def record(self, event: SecurityEventRow) -> None:
        """Non-blocking (store writer queue); safe from the loop thread and from a worker
        thread."""
        ...

    def open_events(self, *, rule_id: str | None = None) -> Sequence[SecurityEventRow]:
        """Open events, optionally of one rule (L8: restricted callers rebuilt from open PD-8
        events at install)."""
        ...


# --- Injected sources (L2: real ones arrive in 12c/12d) --------------------------------------


@dataclass(frozen=True, slots=True)
class RunRecord:
    run_id: str
    project_id: str
    active: bool


class RunRegistry(Protocol):
    """PD-1: the run a CallIntent claims."""

    def get(self, run_id: str) -> RunRecord | None: ...


class LocalHealth(Protocol):
    """PD-13: cached health of a local service (poller in 12d); never probes on the call path."""

    def healthy(self, service: str) -> bool:
        """`service` is a compose service name ("llm", "checker", "parser")."""
        ...


class WeightsVerifier(Protocol):
    """PD-14: the weights of a LOCAL model entry were verified against its `weights_sha256`."""

    def verified(self, alias: str) -> bool: ...


class Classifier(Protocol):
    """`classify.classify` with its registry and policy bound (e.g. `functools.partial`)."""

    def __call__(self, field_paths: Sequence[str], doc_types: Sequence[str]) -> Classification: ...


class DecisionEmitter(Protocol):
    """Emits `egress.decision` for a committed row. The core `Emitter` is per run, the guard is
    per process, so the wiring adapts (A-DP-6 batching lives behind this)."""

    def emit_decision(self, intent: CallIntent, decision: Decision) -> None: ...


@dataclass(frozen=True, slots=True)
class LocalServices:
    """L5: local destinations, from the profile's model_registry base_url hosts plus `parser`."""

    names: frozenset[str]
    """Compose service names."""
    endpoints: Mapping[str, str]
    """Destination string ("llm:8080", "local:llm") -> service name."""


@dataclass(frozen=True, slots=True)
class ScannerPosture:
    """U2: while secret patterns or canaries are placeholders or empty, every external
    destination is blocked (PD-7 / PD-11)."""

    secrets_placeholder: bool
    canaries_placeholder: bool

    @property
    def fail_closed(self) -> bool:
        return self.secrets_placeholder or self.canaries_placeholder


@dataclass(frozen=True, slots=True)
class RuleHit:
    """A failing PD rule: the first one decides (§P.3.2 evaluation order)."""

    rule_id: str
    reason_code: DecisionReason
    decision: EgressDecision = "block"


# --- Exceptions --------------------------------------------------------------------------------


class EgressBlocked(PermissionError):
    """Raised by `GuardedTransport` on a non-allow decision; core/llm and core/fetch map it to
    `errors[]` (DECISION_ERROR_CODE), no retry (INV-3)."""

    def __init__(self, decision: Decision) -> None:
        super().__init__(f"egress blocked: {decision.rule_id} {decision.reason_code}")
        self.decision = decision
        self.reason_code = decision.reason_code


class AuditUnavailable(RuntimeError):
    """PD-5: no log row can be written, so no call may proceed (error AUDIT_UNAVAILABLE)."""

    reason_code = DecisionReason.AUDIT_UNAVAILABLE


class EgressViolation(PermissionError):
    """Strict socket hook: an unguarded socket operation (PD-6 / UNGUARDED_SOCKET)."""

    def __init__(self, destination: str) -> None:
        super().__init__(f"unguarded socket to {destination}")
        self.destination = destination
        self.rule_id = "PD-6"
        self.reason_code = DecisionReason.UNGUARDED_SOCKET


class GuardNotInstalled(RuntimeError):
    """Module-level `egress.check` called before `egress.install`."""
