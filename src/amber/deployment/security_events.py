"""`SecurityEventSink` over the store's `security_event` table (PD-7/8/11/12, U2)."""

from __future__ import annotations

import asyncio
import concurrent.futures
import threading
from collections import deque
from collections.abc import Sequence
from dataclasses import asdict

from amber.core.contract.base import Severity
from amber.core.store.repos.deployment import SecurityEventRecord, SecurityEventRepo
from amber.deployment.egress_types import SecurityEventRow, SecurityEventState


class StoreSecurityEventSink:
    """`record` enqueues without blocking. A write that fails (at enqueue, or later in the
    writer) leaves the sink `failed` for the rest of the process: a lost event (a PD-8
    restriction above all, rebuilt from open events at the next start) must not vanish, so the
    guard treats a failed sink as PD-5. `drain()` (end of run, shutdown, tests) re-raises the
    first failure once; `failures` keeps the last `MAX_FAILURES` exception type names."""

    MAX_FAILURES = 16

    def __init__(self, repo: SecurityEventRepo) -> None:
        self._repo = repo
        self._lock = threading.Lock()
        self._pending: set[concurrent.futures.Future[None]] = set()
        self._failed: list[BaseException] = []
        self._history: deque[str] = deque(maxlen=self.MAX_FAILURES)

    @property
    def failed(self) -> bool:
        with self._lock:
            return bool(self._history)

    @property
    def failures(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._history)

    def record(self, event: SecurityEventRow) -> None:
        try:
            future = self._repo.enqueue(SecurityEventRecord(**asdict(event)))
        except Exception as exc:
            with self._lock:
                self._history.append(type(exc).__name__)
            raise
        with self._lock:
            self._pending.add(future)
        future.add_done_callback(self._settled)

    def open_events(self, *, rule_id: str | None = None) -> Sequence[SecurityEventRow]:
        return [_row(r) for r in self._repo.open_events(rule_id=rule_id)]

    async def drain(self) -> None:
        """Wait for every recorded event; raise the first failed write."""
        with self._lock:
            pending = list(self._pending)
        if pending:
            await asyncio.wait([asyncio.wrap_future(f) for f in pending])
        with self._lock:
            failed, self._failed = self._failed, []
        if failed:
            raise failed[0]

    def _settled(self, future: concurrent.futures.Future[None]) -> None:
        exc = None if future.cancelled() else future.exception()
        with self._lock:
            self._pending.discard(future)
            if future.cancelled():
                exc = concurrent.futures.CancelledError()
            if exc is not None:
                self._history.append(type(exc).__name__)
                if len(self._failed) < self.MAX_FAILURES:
                    self._failed.append(exc)


_SEVERITY: dict[str, Severity] = {"info": "info", "review": "review", "blocking": "blocking"}
_STATE: dict[str, SecurityEventState] = {"open": "open", "cleared": "cleared"}


def _row(r: SecurityEventRecord) -> SecurityEventRow:
    return SecurityEventRow(
        event_id=r.event_id,
        ts=r.ts,
        rule_id=r.rule_id,
        caller=r.caller,
        severity=_SEVERITY[r.severity],
        run_id=r.run_id,
        payload_hash=r.payload_hash,
        state=_STATE[r.state],
        cleared_by=r.cleared_by,
        cleared_at=r.cleared_at,
    )
