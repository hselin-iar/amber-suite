"""Shared public-data repositories: companies (read), products, lead-time evidence rows,
snapshots, fetch receipts and the egress log.

These tables hold public or system data with no scope column (DOC2-overall §2.6), so their
methods take no `ScopeGuard`. Company writes are not here: they live in
`repos/company_write.py`, importable only by vendor_discovery's `mint` and `redirects`
(import-linter contract `company-write-access`; DOC3-vendor_discovery §P.12).
"""

from __future__ import annotations

import concurrent.futures
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from sqlalchemy import Connection, Row, func, insert, select, update

from amber.core.contract.evidence import FetchReceipt
from amber.core.store import schema as t
from amber.core.store.engine import Store
from amber.core.store.errors import SchemaInvalid
from amber.core.store.repos._rows import as_dict

__all__ = [
    "CompanyRecord",
    "CompanyRepo",
    "EgressLogRepo",
    "EgressRow",
    "EvidenceRowRecord",
    "EvidenceRowRepo",
    "FetchReceiptRepo",
    "ProductRecord",
    "ProductRepo",
    "SnapshotRecord",
    "SnapshotRepo",
]

_MAX_REDIRECTS = 16


# --- companies (read) --------------------------------------------------------------------------


@dataclass(frozen=True)
class CompanyRecord:
    company_id: str
    legal_name: str
    legal_form: str | None
    identity_status: str | None
    entity_status: str | None
    status_observed_at: datetime | None
    created_at: datetime


class CompanyRepo:
    """Read access for every specialist; merges and splits are followed by `resolve_id`."""

    def __init__(self, store: Store) -> None:
        self._store = store

    def resolve_id(self, company_id: str) -> list[str]:
        """The live company id(s) for `company_id`: itself, a merge survivor or split successors."""
        with self._store.read() as conn:
            frontier: list[str] = [company_id]
            live: list[str] = []
            for _ in range(_MAX_REDIRECTS):
                nxt: list[str] = []
                for cid in frontier:
                    succ = list(
                        conn.execute(
                            select(t.company_redirect.c.new_company_id)
                            .where(t.company_redirect.c.old_company_id == cid)
                            .order_by(t.company_redirect.c.new_company_id)
                        ).scalars()
                    )
                    if succ:
                        nxt.extend(succ)
                    elif cid not in live:
                        live.append(cid)
                if not nxt:
                    return live
                frontier = nxt
        raise SchemaInvalid(f"company redirect chain from {company_id!r} too long or cyclic")

    def get(self, company_id: str) -> CompanyRecord | None:
        with self._store.read() as conn:
            row = conn.execute(
                select(t.company).where(t.company.c.company_id == company_id)
            ).first()
        return None if row is None else CompanyRecord(**as_dict(row))

    def by_identifier(self, scheme: str, jurisdiction: str, value: str) -> str | None:
        with self._store.read() as conn:
            return conn.execute(
                select(t.company_identifier.c.company_id).where(
                    t.company_identifier.c.scheme == scheme,
                    t.company_identifier.c.jurisdiction == jurisdiction,
                    t.company_identifier.c.value == value,
                )
            ).scalar_one_or_none()

    def identifiers(self, company_id: str) -> list[dict[str, Any]]:
        return self._rows(t.company_identifier, company_id)

    def aliases(self, company_id: str) -> list[dict[str, Any]]:
        return self._rows(t.company_alias, company_id)

    def sites(self, company_id: str) -> list[dict[str, Any]]:
        return self._rows(t.company_site, company_id)

    def links(self, company_id: str) -> list[dict[str, Any]]:
        q = select(t.company_link).where(
            (t.company_link.c.parent_company_id == company_id)
            | (t.company_link.c.child_company_id == company_id)
        )
        with self._store.read() as conn:
            return [as_dict(r) for r in conn.execute(q)]

    def _rows(self, table: Any, company_id: str) -> list[dict[str, Any]]:
        with self._store.read() as conn:
            return [
                as_dict(r)
                for r in conn.execute(select(table).where(table.c.company_id == company_id))
            ]


# --- products ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class ProductRecord:
    product_id: str
    company_id: str
    model: str
    variant: str | None = None
    datasheet_document_id: str | None = None
    version: str | None = None


class ProductRepo:
    def __init__(self, store: Store) -> None:
        self._store = store

    async def add(self, product: ProductRecord) -> None:
        values = dict(product.__dict__)
        await self._store.write(lambda conn: conn.execute(insert(t.product).values(**values)))

    def get(self, product_id: str) -> ProductRecord | None:
        with self._store.read() as conn:
            row = conn.execute(
                select(t.product).where(t.product.c.product_id == product_id)
            ).first()
        return None if row is None else ProductRecord(**as_dict(row))

    def by_company(self, company_id: str) -> list[ProductRecord]:
        q = select(t.product).where(t.product.c.company_id == company_id)
        with self._store.read() as conn:
            return [
                ProductRecord(**as_dict(r))
                for r in conn.execute(q.order_by(t.product.c.product_id))
            ]


# --- lead-time evidence rows -------------------------------------------------------------------


@dataclass(frozen=True)
class EvidenceRowRecord:
    """DOC2-overall §2.6 EvidenceRow with the v1.1 fields (CR lead_time-01)."""

    row_id: str
    source_id: str
    equipment_class: str
    content_hash: str
    original_source_key: str | None = None
    original_source_name: str | None = None
    publisher: str | None = None
    url: str | None = None
    publish_date: date | None = None
    as_of_start: date | None = None
    as_of_end: date | None = None
    retrieved_at: datetime | None = None
    page_quote: str | None = None
    size_band: str | None = None
    construction: str | None = None
    low_weeks: float | None = None
    high_weeks: float | None = None
    point_value: float | None = None
    open_ended: bool = False
    clock_start_event: str | None = None
    clock_end_event: str | None = None
    clock_phrase_quote: str | None = None
    rank: int | None = None
    tier: str | None = None
    verified: bool = False
    verifier_log: Mapping[str, Any] | None = field(default=None)
    snapshot_id: str | None = None


class EvidenceRowRepo:
    def __init__(self, store: Store) -> None:
        self._store = store

    async def add(self, row: EvidenceRowRecord) -> None:
        values = dict(row.__dict__)
        values["verifier_log"] = None if row.verifier_log is None else dict(row.verifier_log)
        await self._store.write(lambda conn: conn.execute(insert(t.evidence_row).values(**values)))

    def get(self, row_id: str) -> EvidenceRowRecord | None:
        with self._store.read() as conn:
            row = conn.execute(
                select(t.evidence_row).where(t.evidence_row.c.row_id == row_id)
            ).first()
        return None if row is None else EvidenceRowRecord(**as_dict(row))

    def by_class(self, equipment_class: str) -> list[EvidenceRowRecord]:
        q = select(t.evidence_row).where(t.evidence_row.c.equipment_class == equipment_class)
        with self._store.read() as conn:
            return [
                EvidenceRowRecord(**as_dict(r))
                for r in conn.execute(q.order_by(t.evidence_row.c.row_id))
            ]


# --- snapshots ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class SnapshotRecord:
    snapshot_id: str
    created_at: datetime
    manifest: Mapping[str, Any]


class SnapshotRepo:
    def __init__(self, store: Store) -> None:
        self._store = store

    async def add(self, snap: SnapshotRecord) -> None:
        values = {**snap.__dict__, "manifest": dict(snap.manifest)}
        await self._store.write(lambda conn: conn.execute(insert(t.snapshot).values(**values)))

    def get(self, snapshot_id: str) -> SnapshotRecord | None:
        with self._store.read() as conn:
            row = conn.execute(
                select(t.snapshot).where(t.snapshot.c.snapshot_id == snapshot_id)
            ).first()
        return None if row is None else SnapshotRecord(**as_dict(row))


# --- fetch receipts (written only by core/fetch) -----------------------------------------------


def _row_receipt(row: Row[Any]) -> FetchReceipt:
    return FetchReceipt.model_validate(as_dict(row))


class FetchReceiptRepo:
    def __init__(self, store: Store) -> None:
        self._store = store

    async def add(self, receipt: FetchReceipt) -> FetchReceipt:
        values = receipt.model_dump(mode="python")
        await self._store.write(lambda conn: conn.execute(insert(t.fetch_receipt).values(**values)))
        return receipt

    def get(self, receipt_id: str) -> FetchReceipt | None:
        with self._store.read() as conn:
            row = conn.execute(
                select(t.fetch_receipt).where(t.fetch_receipt.c.receipt_id == receipt_id)
            ).first()
        return None if row is None else _row_receipt(row)

    def fetched_between(self, start: datetime, end: datetime) -> list[FetchReceipt]:
        """Receipts with `start <= fetched_at <= end`, oldest first."""
        c = t.fetch_receipt.c
        q = select(t.fetch_receipt).where(c.fetched_at >= start, c.fetched_at <= end)
        with self._store.read() as conn:
            return [_row_receipt(r) for r in conn.execute(q.order_by(c.fetched_at, c.receipt_id))]

    async def mark_liveness(self, receipt_id: str, checked_at: datetime) -> FetchReceipt:
        def op(conn: Connection) -> FetchReceipt:
            n = conn.execute(
                update(t.fetch_receipt)
                .where(t.fetch_receipt.c.receipt_id == receipt_id)
                .values(liveness_checked_at=checked_at)
            ).rowcount
            if n != 1:
                raise KeyError(receipt_id)
            row = conn.execute(
                select(t.fetch_receipt).where(t.fetch_receipt.c.receipt_id == receipt_id)
            ).one()
            return _row_receipt(row)

        return await self._store.write(op)


# --- egress log (hash chain; amber.deployment computes the hashes) -----------------------------


@dataclass(frozen=True)
class EgressRow:
    seq: int
    prev_hash: str
    row_hash: str
    ts: datetime
    caller: str
    destination: str
    decision: str
    run_id: str | None = None
    request_id: str | None = None
    correlation_id: str | None = None
    call_kind: str | None = None
    data_class: str | None = None
    destination_class: str | None = None
    rule_id: str | None = None
    reason_code: str | None = None
    payload_hash: str | None = None
    payload_bytes: int | None = None
    redaction_map_hash: str | None = None
    model_id: str | None = None
    profile_hash: str | None = None
    latency_ms: int | None = None
    channel: str | None = None
    """CallChannel (DOC3-private_deployment §P.12, additive); None on rows written before it."""


GENESIS_HASH = "0" * 64


def _append_egress(conn: Connection, row: EgressRow) -> None:
    last = conn.execute(
        select(t.egress_log.c.seq, t.egress_log.c.row_hash)
        .order_by(t.egress_log.c.seq.desc())
        .limit(1)
    ).first()
    want_seq, want_prev = (1, GENESIS_HASH) if last is None else (last.seq + 1, last.row_hash)
    if row.seq != want_seq or row.prev_hash != want_prev:
        raise SchemaInvalid(
            f"egress chain break: got seq {row.seq} prev {row.prev_hash[:12]}, "
            f"expected seq {want_seq} prev {want_prev[:12]}"
        )
    conn.execute(insert(t.egress_log).values(**row.__dict__))


class EgressLogRepo:
    """Append-only; rows arrive in mirror order through the writer queue."""

    def __init__(self, store: Store) -> None:
        self._store = store

    def accepting(self) -> bool:
        """The store writer takes new writes (checked before the mirror line is written)."""
        return self._store.accepting()

    def enqueue(self, row: EgressRow) -> concurrent.futures.Future[None]:
        """Non-blocking insert from the EgressLog writer, from any thread, in call order
        (`Store.enqueue_in_order`); the ChainWriter calls it under its lock, so DB order is
        mirror order. Raises RuntimeError when the writer is not running."""
        return self._store.enqueue_in_order(lambda conn: _append_egress(conn, row))

    async def append(self, row: EgressRow) -> None:
        await self._store.write(lambda conn: _append_egress(conn, row))

    def rows(self, *, after_seq: int = 0, until_seq: int | None = None) -> list[EgressRow]:
        q = select(t.egress_log).where(t.egress_log.c.seq > after_seq)
        if until_seq is not None:
            q = q.where(t.egress_log.c.seq <= until_seq)
        q = q.order_by(t.egress_log.c.seq)
        with self._store.read() as conn:
            return [EgressRow(**as_dict(r)) for r in conn.execute(q)]

    def last_seq(self) -> int:
        with self._store.read() as conn:
            return conn.execute(select(func.coalesce(func.max(t.egress_log.c.seq), 0))).scalar_one()
