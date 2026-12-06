"""RunEvent emitter and event logs (DOC3-overall §3.9; DOC2-overall §2.14, §2.15 C).

`Emitter.emit(kind, payload, *, run_id, ...)` validates the kind and payload (core kinds, or a
registered domain kind in the emitter's own namespace) and hands a `PendingEvent` to an
`EventLog`. The log numbers it: `seq` comes from the store writer (`StoreEventLog`, max + 1
inside the writer transaction) or from a per-run counter (`MemoryEventLog`, tests and the demo).
Every numbered event is published to the log's `EventHub`, which the SSE stream subscribes to.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import hashlib
import itertools
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from pydantic import BaseModel

from amber.core.contract.base import SpecialistId
from amber.core.contract.events import RunEvent
from amber.core.contract.ids import canonical_json, digest26
from amber.core.events import domain
from amber.core.ports import Clock
from amber.core.store.engine import Store
from amber.core.store.repos import EventContext, PendingEvent, RunEventRepo
from amber.core.store.scope import ScopeGuard

__all__ = [
    "Emitter",
    "EventHub",
    "EventLog",
    "MemoryEventLog",
    "StoreEventLog",
    "number",
]


def number(pending: PendingEvent, seq: int) -> RunEvent:
    """The RunEvent for a pending event once its `seq` is known."""
    payload = dict(pending.payload)
    return RunEvent(
        event_id="EV-" + digest26([pending.run_id, seq]),
        seq=seq,
        run_id=pending.run_id,
        request_id=pending.request_id,
        correlation_id=pending.correlation_id,
        parent_run_id=pending.parent_run_id,
        span_id=pending.span_id,
        parent_span_id=pending.parent_span_id,
        node_id=pending.node_id,
        edge_id=pending.edge_id,
        specialist=pending.specialist,
        step_id=pending.step_id,
        ts=pending.ts,
        kind=pending.kind,
        payload=payload,
        payload_hash=hashlib.sha256(canonical_json(payload).encode()).hexdigest(),
        actor=pending.actor,
        scope_id=pending.scope_id,
    )


# --- fan-out --------------------------------------------------------------------------------------


@dataclass
class _Subscriber:
    loop: asyncio.AbstractEventLoop
    queue: asyncio.Queue[RunEvent]


class EventHub:
    """Per-run fan-out of numbered events to live subscribers (thread-safe publish)."""

    def __init__(self) -> None:
        self._subs: dict[str, list[_Subscriber]] = {}
        self._lock = threading.Lock()

    def subscribe(self, run_id: str) -> asyncio.Queue[RunEvent]:
        queue: asyncio.Queue[RunEvent] = asyncio.Queue()
        sub = _Subscriber(asyncio.get_running_loop(), queue)
        with self._lock:
            self._subs.setdefault(run_id, []).append(sub)
        return queue

    def unsubscribe(self, run_id: str, queue: asyncio.Queue[RunEvent]) -> None:
        with self._lock:
            subs = self._subs.get(run_id, [])
            self._subs[run_id] = [s for s in subs if s.queue is not queue]
            if not self._subs[run_id]:
                del self._subs[run_id]

    def subscribers(self, run_id: str) -> int:
        with self._lock:
            return len(self._subs.get(run_id, []))

    def publish(self, event: RunEvent) -> None:
        with self._lock:
            subs = list(self._subs.get(event.run_id, []))
        for sub in subs:
            if sub.loop.is_closed():
                continue
            sub.loop.call_soon_threadsafe(sub.queue.put_nowait, event)


# --- logs -----------------------------------------------------------------------------------------


class EventLog(Protocol):
    """Where events are numbered, kept and read back (`after_seq` resume)."""

    hub: EventHub

    def write(self, pending: PendingEvent) -> None: ...
    def list(self, run_id: str, *, after_seq: int = 0) -> list[RunEvent]: ...


@dataclass
class MemoryEventLog:
    """In-process log: numbers per run, keeps every event (tests, demo)."""

    hub: EventHub = field(default_factory=EventHub)
    events: dict[str, list[RunEvent]] = field(default_factory=lambda: {})
    _counters: dict[str, itertools.count[int]] = field(default_factory=lambda: {})
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def write(self, pending: PendingEvent) -> None:
        with self._lock:
            seq = next(self._counters.setdefault(pending.run_id, itertools.count(1)))
            event = number(pending, seq)
            self.events.setdefault(pending.run_id, []).append(event)
        self.hub.publish(event)

    def list(self, run_id: str, *, after_seq: int = 0) -> list[RunEvent]:
        with self._lock:
            return [e for e in self.events.get(run_id, []) if e.seq > after_seq]

    def all(self) -> list[RunEvent]:
        with self._lock:
            return [e for run in self.events.values() for e in run]


class StoreEventLog:
    """Store-backed log: `seq` is assigned by the store writer (`RunEventRepo.enqueue`).

    The coordinator is the trusted writer: each event is written under a guard for exactly its
    own `scope_id` (one of the run's scopes, chosen by the coordinator). Reads use `read_guard`
    (default: every scope). Event payloads carry ids, hashes and numbers only, never document
    text; a per-caller scope check on the run stream comes with scoped principals (A11).
    """

    def __init__(self, store: Store, read_guard: ScopeGuard | None = None) -> None:
        self._repo = RunEventRepo(store)
        self._guard = read_guard or ScopeGuard.system_scan()
        self.hub = EventHub()
        # `write` runs in the caller's thread (the egress guard emits from worker threads) and
        # `_done` in the store writer's, so the set is only touched under the lock.
        self._pending_lock = threading.Lock()
        self._pending: set[concurrent.futures.Future[RunEvent]] = set()

    def write(self, pending: PendingEvent) -> None:
        guard = ScopeGuard(scope_ids=frozenset({pending.scope_id}), price_view=False)
        future = self._repo.enqueue(guard, pending)
        with self._pending_lock:
            self._pending.add(future)
        future.add_done_callback(self._done)

    def _done(self, future: concurrent.futures.Future[RunEvent]) -> None:
        with self._pending_lock:
            self._pending.discard(future)
        if future.exception() is None:
            self.hub.publish(future.result())

    def flush(self) -> None:
        """Wait for every enqueued write (tests and shutdown)."""
        with self._pending_lock:
            pending = list(self._pending)
        concurrent.futures.wait(pending)

    def list(self, run_id: str, *, after_seq: int = 0) -> list[RunEvent]:
        return self._repo.list(self._guard, run_id, after_seq=after_seq)


# --- emitter --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Emitter:
    """Validates and writes events for one run (or one node of it)."""

    log: EventLog
    context: EventContext

    @classmethod
    def for_run(
        cls,
        log: EventLog,
        *,
        run_id: str,
        request_id: str,
        correlation_id: str,
        scope_id: str,
        clock: Clock,
        parent_run_id: str | None = None,
        actor: str = "system",
    ) -> Emitter:
        return cls(
            log,
            EventContext(
                run_id=run_id,
                request_id=request_id,
                correlation_id=correlation_id,
                scope_id=scope_id,
                clock=clock,
                span_id="SP-" + digest26([run_id, "coordinator"]),
                actor=actor,
                parent_run_id=parent_run_id,
            ),
        )

    def child(
        self,
        *,
        node_id: str | None = None,
        specialist: SpecialistId | None = None,
        actor: str | None = None,
        span: str | None = None,
    ) -> Emitter:
        ctx = self.context
        span_id = "SP-" + digest26([ctx.run_id, span or node_id or actor or "child"])
        return Emitter(
            self.log,
            EventContext(
                run_id=ctx.run_id,
                request_id=ctx.request_id,
                correlation_id=ctx.correlation_id,
                scope_id=ctx.scope_id,
                clock=ctx.clock,
                span_id=span_id,
                actor=actor or ctx.actor,
                specialist=specialist if specialist is not None else ctx.specialist,
                parent_run_id=ctx.parent_run_id,
                parent_span_id=ctx.span_id,
                node_id=node_id if node_id is not None else ctx.node_id,
            ),
        )

    def emit(
        self,
        kind: str,
        payload: Mapping[str, Any] | BaseModel,
        /,
        *,
        edge_id: str | None = None,
    ) -> None:
        body = domain.validate(kind, payload, emitter=self.context.specialist)
        self.log.write(self.context.event(kind, body, edge_id=edge_id))

    def writer(self) -> Callable[[PendingEvent], None]:
        """For `wiring.RunEvents` (ctx.events of a node run)."""
        return self.log.write
