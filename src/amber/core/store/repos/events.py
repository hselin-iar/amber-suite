"""RunEventRepo and TraceBlobRepo (DOC2-overall §2.14; DOC3-overall §3.5, §3.9).

`RunEvent.seq` is assigned inside the writer transaction (max + 1 for the run), so it is
gap-free and ordered however many tasks or threads append at once. The caller's `seq` is
ignored: build events with `EventContext.event(...)` and let the store number them.
"""

from __future__ import annotations

import concurrent.futures
import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, func, insert, select

from amber.core.contract.base import SpecialistId
from amber.core.contract.events import RunEvent, TraceBlobRef
from amber.core.contract.ids import canonical_json, digest26
from amber.core.contract.registries import DataClass
from amber.core.ports import Clock
from amber.core.store import schema as t
from amber.core.store.engine import Store
from amber.core.store.errors import ScopeViolation
from amber.core.store.repos._rows import as_dict
from amber.core.store.scope import ScopeGuard

__all__ = ["EventContext", "PendingEvent", "RunEventRepo", "TraceBlobRepo", "append_event"]


@dataclass(frozen=True)
class PendingEvent:
    """A RunEvent before the writer numbers it."""

    run_id: str
    request_id: str
    correlation_id: str
    parent_run_id: str | None
    span_id: str
    parent_span_id: str | None
    node_id: str | None
    edge_id: str | None
    specialist: SpecialistId | None
    step_id: str | None
    ts: datetime
    kind: str
    payload: Mapping[str, Any]
    actor: str
    scope_id: str


@dataclass(frozen=True)
class EventContext:
    """Who is emitting: the run, span and scope every event of one emitter shares."""

    run_id: str
    request_id: str
    correlation_id: str
    scope_id: str
    clock: Clock
    span_id: str
    actor: str = "system"
    specialist: SpecialistId | None = None
    parent_run_id: str | None = None
    parent_span_id: str | None = None
    node_id: str | None = None
    step_id: str | None = None

    def event(
        self, kind: str, payload: Mapping[str, Any], *, edge_id: str | None = None
    ) -> PendingEvent:
        return PendingEvent(
            run_id=self.run_id,
            request_id=self.request_id,
            correlation_id=self.correlation_id,
            parent_run_id=self.parent_run_id,
            span_id=self.span_id,
            parent_span_id=self.parent_span_id,
            node_id=self.node_id,
            edge_id=edge_id,
            specialist=self.specialist,
            step_id=self.step_id,
            ts=self.clock.now(),
            kind=kind,
            payload=payload,
            actor=self.actor,
            scope_id=self.scope_id,
        )


def append_event(conn: Connection, pending: PendingEvent) -> RunEvent:
    """Number and insert one event inside the caller's writer transaction."""
    last = conn.execute(
        select(func.max(t.run_event.c.seq)).where(t.run_event.c.run_id == pending.run_id)
    ).scalar_one()
    seq = (last or 0) + 1
    payload = dict(pending.payload)
    event = RunEvent(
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
    conn.execute(insert(t.run_event).values(**event.model_dump(mode="python")))
    return event


def _row_event(row: Any) -> RunEvent:
    return RunEvent.model_validate(as_dict(row))


class RunEventRepo:
    def __init__(self, store: Store) -> None:
        self._store = store

    async def append(self, guard: ScopeGuard, pending: PendingEvent) -> RunEvent:
        guard.check_write(pending.scope_id)
        return await self._store.write(lambda conn: append_event(conn, pending))

    def enqueue(
        self, guard: ScopeGuard, pending: PendingEvent
    ) -> concurrent.futures.Future[RunEvent]:
        """Non-blocking append from any thread (`store.enqueue_nowait`)."""
        guard.check_write(pending.scope_id)
        return self._store.enqueue_nowait(lambda conn: append_event(conn, pending))

    def list(self, guard: ScopeGuard, run_id: str, *, after_seq: int = 0) -> list[RunEvent]:
        """A run's events in `seq` order, limited to the guard's scopes."""
        q = select(t.run_event).where(t.run_event.c.run_id == run_id, t.run_event.c.seq > after_seq)
        if not guard.system:
            q = q.where(t.run_event.c.scope_id.in_(guard.scope_ids))
        with self._store.read() as conn:
            return [_row_event(r) for r in conn.execute(q.order_by(t.run_event.c.seq))]

    def by_ref(
        self, guard: ScopeGuard, *, request_id: str | None = None, correlation_id: str | None = None
    ) -> list[RunEvent]:
        """The events of one request or correlation id (exactly one), ordered by time, limited
        to the guard's scopes (`deployment.audit_run` reads with `system_scan`)."""
        if (request_id is None) == (correlation_id is None):
            raise ValueError("give exactly one of request_id, correlation_id")
        col, value = (
            (t.run_event.c.request_id, request_id)
            if request_id is not None
            else (t.run_event.c.correlation_id, correlation_id)
        )
        q = select(t.run_event).where(col == value)
        if not guard.system:
            q = q.where(t.run_event.c.scope_id.in_(guard.scope_ids))
        with self._store.read() as conn:
            rows = conn.execute(
                q.order_by(t.run_event.c.ts, t.run_event.c.run_id, t.run_event.c.seq)
            )
            return [_row_event(r) for r in rows]

    def by_kind(self, guard: ScopeGuard, kinds: list[str], *, since: datetime) -> list[RunEvent]:
        q = select(t.run_event).where(t.run_event.c.kind.in_(kinds), t.run_event.c.ts > since)
        if not guard.system:
            q = q.where(t.run_event.c.scope_id.in_(guard.scope_ids))
        with self._store.read() as conn:
            rows = conn.execute(
                q.order_by(t.run_event.c.ts, t.run_event.c.run_id, t.run_event.c.seq)
            )
            return [_row_event(r) for r in rows]


class TraceBlobRepo:
    """TraceBlob bytes with a data_class; price blobs need `price_view`, every read its scope."""

    def __init__(self, store: Store, clock: Clock) -> None:
        self._store = store
        self._clock = clock

    async def put(
        self, guard: ScopeGuard, data: bytes, *, scope_id: str, data_class: DataClass
    ) -> TraceBlobRef:
        guard.check_write(scope_id)
        sha = hashlib.sha256(data).hexdigest()
        ref = TraceBlobRef(
            ref="TB-" + digest26([scope_id, sha, data_class.value]),
            sha256=sha,
            bytes=len(data),
            data_class=data_class,
        )
        values = {
            "ref": ref.ref,
            "scope_id": scope_id,
            "sha256": sha,
            "bytes": len(data),
            "data_class": data_class.value,
            "content": data,
            "created_at": self._clock.now(),
        }

        def op(conn: Connection) -> None:
            exists = conn.execute(select(t.trace_blob.c.ref).where(t.trace_blob.c.ref == ref.ref))
            if exists.first() is None:
                conn.execute(insert(t.trace_blob).values(**values))

        await self._store.write(op)
        return ref

    def get(self, guard: ScopeGuard, ref: str) -> bytes:
        with self._store.read() as conn:
            row = conn.execute(select(t.trace_blob).where(t.trace_blob.c.ref == ref)).first()
        if row is None:
            raise KeyError(ref)
        guard.check(row.scope_id)
        if not guard.can_see(row.data_class):
            raise ScopeViolation(f"trace blob {ref!r} is price data; access.price_view required")
        return bytes(row.content)

    def refs(self, guard: ScopeGuard, scope_id: str) -> list[TraceBlobRef]:
        guard.check(scope_id)
        q = select(t.trace_blob).where(t.trace_blob.c.scope_id == scope_id)
        with self._store.read() as conn:
            return [
                TraceBlobRef(ref=r.ref, sha256=r.sha256, bytes=r.bytes, data_class=r.data_class)
                for r in conn.execute(q.order_by(t.trace_blob.c.created_at))
            ]
