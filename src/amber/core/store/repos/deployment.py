"""Private-deployment repositories (DOC3-private_deployment §P.5): `deployment/` has no SQL of
its own, it goes through these."""

from __future__ import annotations

import concurrent.futures
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, insert, select

from amber.core.contract.tasks.deployment import CaptureSummary, HardwareProfile
from amber.core.store.engine import Store
from amber.core.store.repos._rows import as_dict
from amber.core.store.schema_deployment import (
    capture_summary,
    hardware_profile,
    security_event,
    smoke_test_result,
)

__all__ = [
    "CaptureSummaryRepo",
    "HardwareProfileRepo",
    "SecurityEventRecord",
    "SecurityEventRepo",
    "SmokeTestResultRepo",
]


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
    """Read/write repository for `CaptureSummary` (registered by `make private-proof`)."""

    def __init__(self, store: Store) -> None:
        self._store = store

    async def put(self, summary: CaptureSummary) -> None:
        """Persist one `CaptureSummary` idempotently by `capture_id`."""
        values = summary.model_dump(mode="python")

        def op(conn: Connection) -> None:
            existing = conn.execute(
                select(capture_summary).where(capture_summary.c.capture_id == summary.capture_id)
            ).first()
            if existing is None:
                conn.execute(insert(capture_summary).values(**values))
                return
            if as_dict(existing) != values:
                raise ValueError(
                    f"capture_id {summary.capture_id!r} already registered with different data"
                )

        await self._store.write(op)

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


class HardwareProfileRepo:
    """Read/write repository for `hardware_profile` (DOC3 §P.5, §P.3.13)."""

    def __init__(self, store: Store) -> None:
        self._store = store

    async def put(self, hw: HardwareProfile) -> None:
        values = hw.model_dump(mode="json")

        def op(conn: Connection) -> None:
            existing = conn.execute(
                select(hardware_profile.c.hw_id).where(hardware_profile.c.hw_id == hw.hw_id)
            ).first()
            if existing is None:
                conn.execute(insert(hardware_profile).values(**values))

        await self._store.write(op)

    def get(self, hw_id: str) -> HardwareProfile | None:
        with self._store.read() as conn:
            row = conn.execute(
                select(hardware_profile).where(hardware_profile.c.hw_id == hw_id)
            ).first()
        return HardwareProfile.model_validate(as_dict(row)) if row is not None else None


class SmokeTestResultRepo:
    """Read/write repository for `smoke_test_result` (DOC3 §P.5, §P.3.13)."""

    def __init__(self, store: Store) -> None:
        self._store = store

    async def put_many(self, rows: Sequence[Mapping[str, Any]]) -> None:
        payloads = [dict(r) for r in rows]
        if not payloads:
            return

        def op(conn: Connection) -> None:
            conn.execute(insert(smoke_test_result), payloads)

        await self._store.write(op)

    def by_protocol(
        self, protocol_hash: str, *, candidate_id: str | None = None
    ) -> list[dict[str, Any]]:
        q = select(smoke_test_result).where(smoke_test_result.c.protocol_hash == protocol_hash)
        if candidate_id is not None:
            q = q.where(smoke_test_result.c.candidate_id == candidate_id)
        with self._store.read() as conn:
            rows = conn.execute(
                q.order_by(
                    smoke_test_result.c.candidate_id,
                    smoke_test_result.c.variant,
                    smoke_test_result.c.repeat,
                    smoke_test_result.c.case_id,
                )
            )
            return [as_dict(r) for r in rows]
