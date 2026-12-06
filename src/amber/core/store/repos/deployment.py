"""Private-deployment repositories (DOC3-private_deployment §P.5): `deployment/` has no SQL of
its own, it goes through these."""

from __future__ import annotations

import concurrent.futures
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Connection, insert, select

from amber.core.contract.tasks.deployment import CaptureSummary
from amber.core.store.engine import Store
from amber.core.store.repos._rows import as_dict
from amber.core.store.schema_deployment import capture_summary, security_event

__all__ = ["CaptureSummaryRepo", "SecurityEventRecord", "SecurityEventRepo"]


@dataclass(frozen=True)
class SecurityEventRecord:
    event_id: str
    ts: datetime
    rule_id: str
    caller: str
    severity: str
    run_id: str | None = None
    payload_hash: str | None = None
    state: str = "open"
    cleared_by: str | None = None
    cleared_at: datetime | None = None


class SecurityEventRepo:
    def __init__(self, store: Store) -> None:
        self._store = store

    def enqueue(self, record: SecurityEventRecord) -> concurrent.futures.Future[None]:
        """Non-blocking insert (`store.enqueue_nowait`); raises RuntimeError when the writer is
        not running."""

        def op(conn: Connection) -> None:
            conn.execute(insert(security_event).values(**record.__dict__))

        return self._store.enqueue_nowait(op)

    def open_events(self, *, rule_id: str | None = None) -> list[SecurityEventRecord]:
        q = select(security_event).where(security_event.c.state == "open")
        if rule_id is not None:
            q = q.where(security_event.c.rule_id == rule_id)
        with self._store.read() as conn:
            rows = conn.execute(q.order_by(security_event.c.ts, security_event.c.event_id))
            return [SecurityEventRecord(**as_dict(r)) for r in rows]


class CaptureSummaryRepo:
    """Read side of `CaptureSummary` (registered by `make private-proof`)."""

    def __init__(self, store: Store) -> None:
        self._store = store

    def get(self, ref: str) -> CaptureSummary | None:
        """By `capture:<capture_id>` or the registered `sha256:<hex>` file hash; None when not
        registered, or when two rows share the hash. The row is validated by the contract model,
        so a malformed `file_sha256` raises; the capture file itself is not stored or re-hashed."""
        if ref.startswith("sha256:"):
            where = capture_summary.c.file_sha256 == ref
        else:
            where = capture_summary.c.capture_id == ref.removeprefix("capture:")
        with self._store.read() as conn:
            rows = conn.execute(select(capture_summary).where(where).limit(2)).all()
        return CaptureSummary.model_validate(as_dict(rows[0])) if len(rows) == 1 else None
