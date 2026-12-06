"""`deployment.audit_run` helpers (DOC3-private_deployment §P.3.6): the `AuditSources` every
store read goes through, and the pure parts of the steps (run resolution, chain gaps, the
event/receipt join, anomalies). Findings are built in `steps/audit_run.py`.

All reads use `ScopeGuard.system_scan()` where scoped; nothing here writes.

Join without a shared key (llm.call events carry no body hash, FetchReceipt no request_id):
model rows are matched to `llm.call` events by count per node run; fetch/search/registry allow
rows to receipts by URL host inside the run window. What counting cannot decide is returned as
ambiguous, never as a match.
"""

from __future__ import annotations

import threading
from collections import Counter, deque
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Final, Literal, Protocol
from urllib.parse import urlsplit

from amber.core.contract.events import RunEvent
from amber.core.contract.evidence import FetchReceipt
from amber.core.contract.ids import digest26
from amber.core.contract.tasks.deployment import CaptureSummary, RunRef
from amber.core.ports import Clock
from amber.core.store.engine import Store
from amber.core.store.repos import (
    EgressLogRepo,
    EgressRow,
    FetchReceiptRepo,
    ResultRepo,
    RunEventRepo,
    TraceBlobRepo,
)
from amber.core.store.repos.deployment import CaptureSummaryRepo
from amber.core.store.scope import ScopeGuard
from amber.deployment.egress_log import ChainWriter
from amber.deployment.egress_types import ChainIssueKind, ChainReport
from amber.deployment.runtime import DeploymentRuntime

__all__ = [
    "AuditSources",
    "ChainGap",
    "JoinResult",
    "RunWindow",
    "StoreAuditSources",
    "bind_audit_sources",
    "chain_gap",
    "current_audit_sources",
    "event_run_id",
    "join_models",
    "join_receipts",
    "peak_per_minute",
    "resolve_run",
]

GapKind = Literal["missing_seq", "chain_break", "mirror_mismatch"]
RECEIPT_KINDS: Final = frozenset({"fetch", "search", "registry"})
RATE_WINDOW: Final = timedelta(seconds=60)


class AuditSources(Protocol):
    """Every read `audit_run` makes outside the request and the config files."""

    async def flush(self) -> None: ...
    def egress_rows(self, after: int = 0, until: int | None = None) -> Sequence[EgressRow]: ...
    def verify_chain(self, first_seq: int, last_seq: int) -> ChainReport: ...
    def seq_range(self, run_id: str) -> tuple[int, int] | None: ...
    def run_events(self, ref: RunRef) -> Sequence[RunEvent]: ...
    def envelopes(self, ref: RunRef) -> Sequence[tuple[str, str, dict[str, Any]]]:
        """`(result_id, scope_id, envelope JSON)`."""
        ...

    def blob(self, ref: str) -> bytes | None: ...
    def capture(self, ref: str) -> CaptureSummary | None: ...
    def receipts(self, start: datetime, end: datetime) -> Sequence[FetchReceipt]: ...
    def log_lines(self) -> Iterator[tuple[str, int, str]]:
        """`(file name, line number, text)` of the JSONL mirror and `logs/*.log`."""
        ...


class StoreAuditSources:
    """The store- and file-backed sources of one process."""

    def __init__(
        self,
        store: Store,
        *,
        log: ChainWriter,
        logs_dir: Path,
        mirror_name: str,
        clock: Clock,
        seq_range: Any,
    ) -> None:
        self._log = log
        self._logs_dir = logs_dir
        self._mirror_name = mirror_name
        self._seq_range = seq_range
        self._egress = EgressLogRepo(store)
        self._events = RunEventRepo(store)
        self._results = ResultRepo(store)
        self._blobs = TraceBlobRepo(store, clock)
        self._captures = CaptureSummaryRepo(store)
        self._receipts = FetchReceiptRepo(store)
        self._guard = ScopeGuard.system_scan()

    @classmethod
    def for_runtime(cls, rt: DeploymentRuntime, store: Store) -> StoreAuditSources:
        """`store` must be the one `build_runtime` was given."""
        return cls(
            store,
            log=rt.log,
            logs_dir=rt.logs_dir,
            mirror_name="egress.jsonl",
            clock=rt.clock,
            seq_range=rt.emitter.seq_range,
        )

    async def flush(self) -> None:
        await self._log.flush()

    def egress_rows(self, after: int = 0, until: int | None = None) -> Sequence[EgressRow]:
        return self._egress.rows(after_seq=after, until_seq=until)

    def verify_chain(self, first_seq: int, last_seq: int) -> ChainReport:
        return self._log.verify_chain(first_seq, last_seq)

    def seq_range(self, run_id: str) -> tuple[int, int] | None:
        return self._seq_range(run_id)

    def run_events(self, ref: RunRef) -> Sequence[RunEvent]:
        return self._events.by_ref(
            self._guard, request_id=ref.request_id, correlation_id=ref.correlation_id
        )

    def envelopes(self, ref: RunRef) -> Sequence[tuple[str, str, dict[str, Any]]]:
        return self._results.stored_by_ref(
            self._guard, request_id=ref.request_id, correlation_id=ref.correlation_id
        )

    def blob(self, ref: str) -> bytes | None:
        try:
            return self._blobs.get(self._guard, ref)
        except KeyError:
            return None

    def capture(self, ref: str) -> CaptureSummary | None:
        return self._captures.get(ref)

    def receipts(self, start: datetime, end: datetime) -> Sequence[FetchReceipt]:
        return self._receipts.fetched_between(start, end)

    def log_lines(self) -> Iterator[tuple[str, int, str]]:
        paths = [self._logs_dir / self._mirror_name, *sorted(self._logs_dir.glob("*.log"))]
        for path in paths:
            if not path.is_file():
                continue
            with path.open("r", encoding="utf-8", errors="replace") as f:
                for number, line in enumerate(f, start=1):
                    yield path.name, number, line


_sources: AuditSources | None = None
_SOURCES_LOCK = threading.Lock()


def bind_audit_sources(sources: AuditSources | None) -> None:
    """Make `sources` what `audit_run` reads (None unbinds); the process wiring calls it next
    to `bind_runtime`."""
    global _sources
    with _SOURCES_LOCK:
        _sources = sources


def current_audit_sources() -> AuditSources | None:
    return _sources


# --- run resolution (step 1) ----------------------------------------------------------------------


def event_run_id(event: RunEvent) -> str:
    """The run id egress rows of this event's work carry: a node's events sit on the root
    stream, its rows under `RUN-<h(root, node)>` (core/coordinator/scheduler.py)."""
    if event.node_id is None:
        return event.run_id
    return "RUN-" + digest26([event.run_id, event.node_id])


@dataclass(frozen=True)
class RunWindow:
    run_ids: frozenset[str]
    events: tuple[RunEvent, ...]
    rows: tuple[EgressRow, ...]
    """The run's rows, in seq order."""
    unattributed_sockets: tuple[EgressRow, ...]
    """`socket` rows with no run inside the segment (§P.3.4 observe mode)."""
    segment: tuple[EgressRow, ...]
    """Every row (any run) from `first_seq` to `last_seq`."""
    history: tuple[EgressRow, ...]
    """Rows before `first_seq` (new_destination history)."""
    first_seq: int | None
    last_seq: int | None
    first_ts: datetime | None
    last_ts: datetime | None

    @property
    def found(self) -> bool:
        return bool(self.events or self.rows or self.first_seq is not None)


def resolve_run(sources: AuditSources, refs: Sequence[RunRef], *, exclude_run_id: str) -> RunWindow:
    """Expand request or correlation ids (an eval run's, several) to their run ids, events and
    log rows. `exclude_run_id` is the audit's own run. `first_seq..last_seq` also covers the
    seqs this process committed for those runs, so rows deleted from the end of the DB are
    still expected."""
    if any(r.eval_run_id is not None for r in refs):
        raise ValueError("resolve_run takes request or correlation refs; expand eval runs first")
    seen: dict[str, RunEvent] = {}
    for ref in refs:
        for e in sources.run_events(ref):
            if exclude_run_id not in (e.run_id, event_run_id(e)):
                seen.setdefault(e.event_id, e)
    events = tuple(seen.values())
    run_ids = {e.run_id for e in events} | {event_run_id(e) for e in events}
    every = sources.egress_rows()
    request_ids = {r.request_id for r in refs if r.request_id is not None}
    correlation_ids = {r.correlation_id for r in refs if r.correlation_id is not None}

    def named(row: EgressRow) -> bool:
        return row.request_id in request_ids or row.correlation_id in correlation_ids

    run_ids |= {r.run_id for r in every if named(r) and r.run_id is not None}
    run_ids.discard(exclude_run_id)
    rows = tuple(
        r for r in every if r.run_id != exclude_run_id and (named(r) or r.run_id in run_ids)
    )
    seqs = [r.seq for r in rows]
    for run_id in sorted(run_ids):
        seqs.extend(sources.seq_range(run_id) or ())
    first, last = (min(seqs), max(seqs)) if seqs else (None, None)
    segment = tuple(r for r in every if first is not None and first <= r.seq <= (last or first))
    stamps = [e.ts for e in events] + [r.ts for r in rows]
    return RunWindow(
        run_ids=frozenset(run_ids),
        events=events,
        rows=rows,
        unattributed_sockets=tuple(
            r for r in segment if r.call_kind == "socket" and r.run_id is None
        ),
        segment=segment,
        history=tuple(r for r in every if first is not None and r.seq < first),
        first_seq=first,
        last_seq=last,
        first_ts=min(stamps, default=None),
        last_ts=max(stamps, default=None),
    )


# --- chain (step 2) -------------------------------------------------------------------------------

_GAP_OF: Final[dict[ChainIssueKind, tuple[int, GapKind]]] = {
    "seq_gap": (0, "missing_seq"),
    "db_behind": (0, "missing_seq"),
    "mirror_mismatch": (1, "mirror_mismatch"),
    "mirror_missing": (1, "mirror_mismatch"),
    "prev_hash_mismatch": (2, "chain_break"),
    "row_hash_mismatch": (2, "chain_break"),
}


@dataclass(frozen=True)
class ChainGap:
    kind: GapKind
    first_bad_seq: int
    counts: dict[str, int]
    """Chain issue kind -> count."""


def chain_gap(report: ChainReport) -> ChainGap | None:
    """The gap at the lowest bad seq. At one seq a missing row outranks a mirror difference,
    which outranks a hash break (a DB-only edit is `mirror_mismatch`, an edit of both is
    `chain_break`). Rows missing from the end of both DB and mirror raise no issue in
    `verify_chain`, so a short count is `missing_seq` too."""
    if report.issues:
        counts = Counter(i.kind for i in report.issues)
        seq, _, kind = min((i.seq, *_GAP_OF[i.kind]) for i in report.issues)
        return ChainGap(kind=kind, first_bad_seq=seq, counts=dict(counts))
    expected = report.last_seq - report.first_seq
    if report.rows_checked < expected:
        return ChainGap(
            kind="missing_seq",
            first_bad_seq=report.first_seq + report.rows_checked + 1,
            counts={"seq_gap": expected - report.rows_checked},
        )
    return None


# --- join (step 3) --------------------------------------------------------------------------------


@dataclass(frozen=True)
class JoinResult:
    missing: tuple[tuple[str, int], ...] = ()
    """(step ref, count) of steps with no log row."""
    extra: tuple[tuple[str, int, int], ...] = ()
    """(step ref, count, first seq) of rows with no step."""
    ambiguous: tuple[tuple[str, str], ...] = ()
    """(step ref, reason): counting cannot decide."""
    matched: int = 0


def join_models(window: RunWindow) -> JoinResult:
    """Per node run: every successful `llm.call` needs an allow row; a failed one may have an
    allow row, a block row or none (it failed before the guard)."""
    ok: Counter[str] = Counter()
    failed: Counter[str] = Counter()
    for e in window.events:
        if e.kind == "llm.call":
            (failed if e.payload.get("error_type") else ok)[event_run_id(e)] += 1
    allowed: dict[str, list[int]] = {}
    blocked: Counter[str] = Counter()
    for r in window.rows:
        if r.call_kind != "model" or r.run_id is None:
            continue
        if r.decision == "block":
            blocked[r.run_id] += 1
        else:
            allowed.setdefault(r.run_id, []).append(r.seq)
    missing: list[tuple[str, int]] = []
    extra: list[tuple[str, int, int]] = []
    ambiguous: list[tuple[str, str]] = []
    matched = 0
    for run_id in sorted({*ok, *failed, *allowed}):
        seqs = allowed.get(run_id, [])
        n, n_ok, n_failed = len(seqs), ok[run_id], failed[run_id]
        ref = f"model:{run_id}"
        if n < n_ok:
            missing.append((ref, n_ok - n))
        elif n > n_ok + n_failed:
            extra.append((ref, n - n_ok - n_failed, seqs[n_ok + n_failed]))
        elif n_failed > (n - n_ok) + blocked[run_id]:
            ambiguous.append((ref, "a failed llm.call has no row it can be matched to"))
        else:
            matched += n
    return JoinResult(tuple(missing), tuple(extra), tuple(ambiguous), matched)


def join_receipts(window: RunWindow, receipts: Sequence[FetchReceipt]) -> JoinResult:
    """Per destination host: allow rows of kind fetch/search/registry against receipts whose
    url or final_url is on that host. No receipt at all: extra rows. Fewer receipts than rows
    (redirect hops, robots.txt): ambiguous."""
    rows: dict[str, list[int]] = {}
    for r in window.rows:
        if r.call_kind in RECEIPT_KINDS and r.decision != "block":
            rows.setdefault(r.destination.rpartition(":")[0].lower(), []).append(r.seq)
    have: Counter[str] = Counter()
    for receipt in receipts:
        have.update({urlsplit(u).hostname or "" for u in (receipt.url, receipt.final_url)})
    extra: list[tuple[str, int, int]] = []
    ambiguous: list[tuple[str, str]] = []
    matched = 0
    for host, seqs in sorted(rows.items()):
        # The step ref names the first row, not the host: a hostname can carry data.
        ref = f"receipt:seq-{seqs[0]}"
        if have[host] == 0:
            extra.append((ref, len(seqs), seqs[0]))
        elif have[host] < len(seqs):
            ambiguous.append((ref, f"{len(seqs)} rows for {have[host]} receipts of the host"))
        else:
            matched += len(seqs)
    return JoinResult(extra=tuple(extra), ambiguous=tuple(ambiguous), matched=matched)


# --- anomalies (step 8) ---------------------------------------------------------------------------


def peak_per_minute(stamps: Sequence[datetime]) -> int:
    """The most calls in any 60 s window (the guard's PD-8 window)."""
    window: deque[datetime] = deque()
    peak = 0
    for ts in sorted(stamps):
        while window and ts - window[0] >= RATE_WINDOW:
            window.popleft()
        window.append(ts)
        peak = max(peak, len(window))
    return peak
