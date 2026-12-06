"""Private-deployment repositories (DOC3-private_deployment §P.5): `deployment/` has no SQL of
its own, it goes through these."""

from __future__ import annotations

import concurrent.futures
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, insert, select

from amber.core.contract.tasks.deployment import CaptureSummary, HardwareProfile, ParityReport
from amber.core.store.engine import Store
from amber.core.store.repos._rows import as_dict
from amber.core.store.schema_deployment import (
    capture_summary,
    hardware_profile,
    parity_report,
    security_event,
    smoke_test_result,
)

__all__ = [
    "CaptureSummaryRepo",
    "HardwareProfileRepo",
    "ParityReportRecord",
    "ParityReportRepo",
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


@dataclass(frozen=True)
class ParityReportRecord:
    """The `parity_report` row (DOC2 §S.6). The table keeps the report's index columns; the full
    `ParityReport` (prompt and rule-pack versions per side) is the JSON file whose hash is
    `report_sha256`."""

    report_id: str
    comparison_kind: str
    baseline_eval_run_id: str | None
    candidate_eval_run_id: str | None
    case_set_hash: str
    baseline_profile_hash: str
    candidate_profile_hash: str
    baseline_models: list[dict[str, Any]]
    candidate_models: list[dict[str, Any]]
    hw_id: str | None
    created_at: datetime
    rows: list[dict[str, Any]]
    pd20_fired: bool
    pd20_specialists: list[str]
    disclosure_text: str
    report_sha256: str


class ParityReportRepo:
    """Append-only repository for `parity_report` (written by `compare_runs` / `amber-deploy
    compare --register`); a second put of the same report is a no-op, a different one under the
    same id is refused."""

    def __init__(self, store: Store) -> None:
        self._store = store

    @staticmethod
    def _values(report: ParityReport) -> dict[str, Any]:
        data = report.model_dump(mode="json")
        hw = report.candidate.hardware or report.baseline.hardware
        return {
            "report_id": report.report_id,
            "comparison_kind": report.comparison_kind,
            "baseline_eval_run_id": report.baseline.eval_run_id,
            "candidate_eval_run_id": report.candidate.eval_run_id,
            "case_set_hash": report.case_set_hash,
            "baseline_profile_hash": report.baseline.profile_hash,
            "candidate_profile_hash": report.candidate.profile_hash,
            "baseline_models": data["baseline"]["models"],
            "candidate_models": data["candidate"]["models"],
            "hw_id": None if hw is None else hw.hw_id,
            "created_at": report.created_at,
            "rows": data["rows"],
            "pd20_fired": report.pd20_fired,
            "pd20_specialists": list(report.pd20_specialists),
            "disclosure_text": report.disclosure_text,
            "report_sha256": report.report_sha256,
        }

    async def put(self, report: ParityReport) -> None:
        values = self._values(report)

        def op(conn: Connection) -> None:
            existing = conn.execute(
                select(parity_report.c.report_sha256).where(
                    parity_report.c.report_id == report.report_id
                )
            ).first()
            if existing is None:
                conn.execute(insert(parity_report).values(**values))
                return
            if existing[0] != report.report_sha256:
                raise ValueError(
                    f"report_id {report.report_id!r} already registered with another report"
                )

        await self._store.write(op)

    def get(self, report_id: str) -> ParityReportRecord | None:
        with self._store.read() as conn:
            row = conn.execute(
                select(parity_report).where(parity_report.c.report_id == report_id)
            ).first()
        return None if row is None else ParityReportRecord(**as_dict(row))
