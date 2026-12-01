"""Scoped repository for bid leveling store entities (DOC3-bid_leveling §P.5)."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal, cast

from pydantic import BaseModel
from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Integer,
    MetaData,
    Numeric,
    String,
    Table,
    Text,
    and_,
    delete,
    select,
)
from sqlalchemy.engine import Connection, Dialect
from sqlalchemy.types import TypeDecorator

from amber.core.ports import Clock
from amber.core.store import REDACTED, ScopeGuard, Store
from amber.specialists.bid_leveling.models import (
    BaselineLineRec,
    BidderBundle,
)

__all__ = [
    "BidLevelingRepo",
    "PeerStats",
    "ScopeBaselineRec",
    "SuppressedPeerStats",
]


class _UtcDT(TypeDecorator[datetime]):
    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        del dialect
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime refused")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value: Any, dialect: Dialect) -> datetime | None:
        del dialect
        if value is None:
            return None
        assert isinstance(value, datetime)
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


_LOCAL_META = MetaData()

_bl_scope_baseline = Table(
    "bl_scope_baseline",
    _LOCAL_META,
    Column("scope_id", String, primary_key=True),
    Column("baseline_id", String, primary_key=True),
    Column("package_id", String, nullable=False),
    Column("result_id", String, nullable=False),
    Column("version", Integer, nullable=False),
    Column("currency_status", String, nullable=False),
    Column("record", JSON, nullable=False),
    Column("created_at", _UtcDT(), nullable=False),
)

_bl_baseline_line = Table(
    "bl_baseline_line",
    _LOCAL_META,
    Column("scope_id", String, primary_key=True),
    Column("baseline_id", String, primary_key=True),
    Column("baseline_line_id", String, primary_key=True),
    Column("result_id", String, nullable=False),
    Column("spec_ref", String, nullable=False),
    Column("required_by", String, nullable=False),
    Column("superseded_by", String, nullable=True),
    Column("record", JSON, nullable=False),
    Column("created_at", _UtcDT(), nullable=False),
)

_bl_bid = Table(
    "bl_bid",
    _LOCAL_META,
    Column("scope_id", String, primary_key=True),
    Column("result_id", String, primary_key=True),
    Column("bidder_id", String, primary_key=True),
    Column("package_id", String, nullable=False),
    Column("company_id", String, nullable=True),
    Column("currency", String, nullable=False),
    Column("bidder_state", String, nullable=False),
    Column("record", JSON, nullable=False),
    Column("created_at", _UtcDT(), nullable=False),
)


def _json_table(name: str, key_col: str, *extra: Column[object]) -> Table:
    return Table(
        name,
        _LOCAL_META,
        Column("scope_id", String, primary_key=True),
        Column("result_id", String, primary_key=True),
        Column(key_col, String, primary_key=True),
        *extra,
        Column("record", JSON, nullable=False),
        Column("created_at", _UtcDT(), nullable=False),
    )


_bl_clause = _json_table("bl_clause", "clause_id")
_bl_bid_term = _json_table("bl_bid_term", "term_id", Column("bidder_id", String, nullable=False))
_bl_delivery_claim = _json_table(
    "bl_delivery_claim", "claim_id", Column("bidder_id", String, nullable=False)
)
_bl_line_mapping = _json_table(
    "bl_line_mapping",
    "mapping_id",
    Column("bidder_id", String, nullable=False),
    Column("baseline_line_id", String, nullable=False),
)
_bl_bidder_identity = _json_table(
    "bl_bidder_identity", "bidder_id", Column("company_id", String, nullable=True)
)
_bl_entity_binding = _json_table(
    "bl_entity_binding",
    "bidder_id",
    Column("company_id", String, nullable=False),
    Column("source_finding_id", String, nullable=False),
)

_bl_bid_line = Table(
    "bl_bid_line",
    _LOCAL_META,
    Column("scope_id", String, primary_key=True),
    Column("result_id", String, primary_key=True),
    Column("bid_line_id", String, primary_key=True),
    Column("bidder_id", String, nullable=False),
    Column("baseline_line_id", String, nullable=True),
    Column("kind", String, nullable=False),
    Column("amount", Numeric(18, 4), nullable=True),
    Column("currency", String, nullable=False),
    Column("record", JSON, nullable=False),
    Column("created_at", _UtcDT(), nullable=False),
)

_bl_adjustment = Table(
    "bl_adjustment",
    _LOCAL_META,
    Column("scope_id", String, primary_key=True),
    Column("result_id", String, primary_key=True),
    Column("adj_id", String, primary_key=True),
    Column("bidder_id", String, nullable=False),
    Column("baseline_line_id", String, nullable=False),
    Column("bucket", String, nullable=False),
    Column("low", Numeric(18, 4), nullable=True),
    Column("high", Numeric(18, 4), nullable=True),
    Column("record", JSON, nullable=False),
    Column("created_at", _UtcDT(), nullable=False),
)

_bl_leveled_range = Table(
    "bl_leveled_range",
    _LOCAL_META,
    Column("scope_id", String, primary_key=True),
    Column("result_id", String, primary_key=True),
    Column("bidder_id", String, primary_key=True),
    Column("base", Numeric(18, 4), nullable=False),
    Column("stated_sum", Numeric(18, 4), nullable=False),
    Column("est_low", Numeric(18, 4), nullable=False),
    Column("est_high", Numeric(18, 4), nullable=False),
    Column("low", Numeric(18, 4), nullable=False),
    Column("high", Numeric(18, 4), nullable=False),
    Column("unpriced_count", Integer, nullable=False),
    Column("range_open", Boolean, nullable=False),
    Column("record", JSON, nullable=False),
    Column("created_at", _UtcDT(), nullable=False),
)

_bl_commercial_risk = Table(
    "bl_commercial_risk",
    _LOCAL_META,
    Column("scope_id", String, primary_key=True),
    Column("result_id", String, primary_key=True),
    Column("risk_id", String, primary_key=True),
    Column("bidder_id", String, nullable=False),
    Column("c_code", String, nullable=False),
    Column("exposure_low", Numeric(18, 4), nullable=True),
    Column("exposure_trend", Numeric(18, 4), nullable=True),
    Column("exposure_high", Numeric(18, 4), nullable=True),
    Column("record", JSON, nullable=False),
    Column("created_at", _UtcDT(), nullable=False),
)

_bl_screen_row = Table(
    "bl_screen_row",
    _LOCAL_META,
    Column("scope_id", String, primary_key=True),
    Column("result_id", String, primary_key=True),
    Column("screen_row_id", String, primary_key=True),
    Column("bidder_id", String, nullable=False),
    Column("screen_id", String, nullable=False),
    Column("distance_pct", Numeric(12, 6), nullable=True),
    Column("fired", Boolean, nullable=False),
    Column("record", JSON, nullable=False),
    Column("created_at", _UtcDT(), nullable=False),
)

_bl_clarification_draft = Table(
    "bl_clarification_draft",
    _LOCAL_META,
    Column("scope_id", String, primary_key=True),
    Column("result_id", String, primary_key=True),
    Column("draft_id", String, primary_key=True),
    Column("bidder_id", String, nullable=False),
    Column("text", Text, nullable=False),
    Column("record", JSON, nullable=False),
    Column("created_at", _UtcDT(), nullable=False),
)

_bl_index_snapshot_ref = _json_table("bl_index_snapshot_ref", "snapshot_id")

_RESULT_TABLES: dict[str, tuple[Table, str]] = {
    "bl_bidder_identity": (_bl_bidder_identity, "bidder_id"),
    "bl_clarification_draft": (_bl_clarification_draft, "draft_id"),
    "bl_index_snapshot_ref": (_bl_index_snapshot_ref, "snapshot_id"),
}


@dataclass(frozen=True)
class ScopeBaselineRec:
    baseline_id: str
    package_id: str
    scope_id: str
    result_id: str
    version: int
    currency_status: str
    lines: tuple[BaselineLineRec, ...]
    doc_hashes: Mapping[str, str]
    addenda_applied: tuple[int, ...] = ()


@dataclass(frozen=True)
class PeerStats:
    baseline_line_id: str
    n: int
    median: Decimal
    geomean: Decimal
    min_amount: Decimal
    max_amount: Decimal
    currency: str


@dataclass(frozen=True)
class SuppressedPeerStats:
    baseline_line_id: str
    n: int
    reason: Literal["n<3", "PRICE_VIEW_REQUIRED"]


def _dec_or_none(val: Decimal | None) -> Decimal | None:
    return Decimal(str(val)) if val is not None else None


def _upsert(
    conn: Connection, table: Table, pkeys: Mapping[str, Any], values: Mapping[str, Any]
) -> None:
    preds = [table.c[k] == v for k, v in pkeys.items()]
    conn.execute(delete(table).where(and_(*preds)))
    conn.execute(table.insert().values(**values))


class BidLevelingRepo:
    """Scoped SQLite WAL / Postgres repository for bid_leveling (DOC3 §P.5)."""

    def __init__(self, store: Store, clock: Clock) -> None:
        self._store = store
        self._clock = clock

    async def save_baseline(
        self,
        baseline: ScopeBaselineRec,
        *,
        scope_id: str,
        guard: ScopeGuard,
    ) -> None:
        guard.check_write(scope_id)
        now = self._clock.now()
        payload = {
            "baseline_id": baseline.baseline_id,
            "package_id": baseline.package_id,
            "version": baseline.version,
            "currency_status": baseline.currency_status,
            "doc_hashes": dict(baseline.doc_hashes),
            "addenda_applied": list(baseline.addenda_applied),
        }

        def _op(conn: Connection) -> None:
            _upsert(
                conn,
                _bl_scope_baseline,
                {"scope_id": scope_id, "baseline_id": baseline.baseline_id},
                {
                    "scope_id": scope_id,
                    "baseline_id": baseline.baseline_id,
                    "package_id": baseline.package_id,
                    "result_id": baseline.result_id,
                    "version": baseline.version,
                    "currency_status": baseline.currency_status,
                    "record": payload,
                    "created_at": now,
                },
            )
            conn.execute(
                delete(_bl_baseline_line).where(
                    and_(
                        _bl_baseline_line.c.scope_id == scope_id,
                        _bl_baseline_line.c.baseline_id == baseline.baseline_id,
                    )
                )
            )
            for line in baseline.lines:
                conn.execute(
                    _bl_baseline_line.insert().values(
                        scope_id=scope_id,
                        baseline_id=baseline.baseline_id,
                        baseline_line_id=line.line_id,
                        result_id=baseline.result_id,
                        spec_ref=line.spec_ref,
                        required_by=line.required_by,
                        superseded_by=line.superseded_by,
                        record={
                            "line_id": line.line_id,
                            "baseline_id": baseline.baseline_id,
                            "text": line.text,
                            "spec_ref": line.spec_ref,
                            "taxonomy_family": line.taxonomy_family,
                            "quantity": str(line.quantity) if line.quantity is not None else None,
                            "unit": line.unit,
                            "required_by": line.required_by,
                            "superseded_by": line.superseded_by,
                            "item_ids": list(line.item_ids),
                            "evidence_ids": list(line.evidence_ids),
                        },
                        created_at=now,
                    )
                )

        await self._store.write(_op)

    def get_baseline(
        self,
        baseline_id: str,
        *,
        scope_id: str,
        guard: ScopeGuard,
    ) -> ScopeBaselineRec | None:
        guard.check(scope_id)
        with self._store.read() as conn:
            head = (
                conn.execute(
                    select(_bl_scope_baseline).where(
                        and_(
                            _bl_scope_baseline.c.scope_id == scope_id,
                            _bl_scope_baseline.c.baseline_id == baseline_id,
                        )
                    )
                )
                .mappings()
                .first()
            )
            if head is None:
                return None
            line_rows = conn.execute(
                select(_bl_baseline_line)
                .where(
                    and_(
                        _bl_baseline_line.c.scope_id == scope_id,
                        _bl_baseline_line.c.baseline_id == baseline_id,
                    )
                )
                .order_by(_bl_baseline_line.c.baseline_line_id)
            ).mappings()
            lines = tuple(
                BaselineLineRec(
                    line_id=str(r["record"]["line_id"]),
                    baseline_id=baseline_id,
                    text=str(r["record"]["text"]),
                    spec_ref=str(r["record"]["spec_ref"]),
                    taxonomy_family=r["record"].get("taxonomy_family"),
                    quantity=(
                        Decimal(str(r["record"]["quantity"]))
                        if r["record"].get("quantity") is not None
                        else None
                    ),
                    unit=r["record"].get("unit"),
                    required_by=r["record"]["required_by"],
                    superseded_by=r["record"].get("superseded_by"),
                    item_ids=tuple(r["record"].get("item_ids") or ()),
                    evidence_ids=tuple(r["record"].get("evidence_ids") or ()),
                )
                for r in line_rows
            )
            rec = head["record"]
            raw_hashes = cast(Mapping[str, Any], rec.get("doc_hashes") or {})
            return ScopeBaselineRec(
                baseline_id=baseline_id,
                package_id=str(head["package_id"]),
                scope_id=scope_id,
                result_id=str(head["result_id"]),
                version=int(head["version"]),
                currency_status=str(head["currency_status"]),
                lines=lines,
                doc_hashes={str(k): str(v) for k, v in raw_hashes.items()},
                addenda_applied=tuple(int(x) for x in (rec.get("addenda_applied") or ())),
            )

    async def save_bundle(
        self,
        bundle: BidderBundle,
        *,
        package_id: str,
        result_id: str,
        guard: ScopeGuard,
    ) -> None:
        guard.check_write(bundle.scope_id)
        now = self._clock.now()
        scope_id = bundle.scope_id

        def _op(conn: Connection) -> None:
            _upsert(
                conn,
                _bl_bid,
                {"scope_id": scope_id, "result_id": result_id, "bidder_id": bundle.bidder_id},
                {
                    "scope_id": scope_id,
                    "result_id": result_id,
                    "bidder_id": bundle.bidder_id,
                    "package_id": package_id,
                    "company_id": bundle.company_id,
                    "currency": bundle.currency,
                    "bidder_state": bundle.bidder_state,
                    "record": {
                        "bidder_id": bundle.bidder_id,
                        "scope_id": scope_id,
                        "company_id": bundle.company_id,
                        "bid_date": bundle.bid_date.isoformat(),
                        "currency": bundle.currency,
                        "bidder_state": bundle.bidder_state,
                        "acknowledged_addenda": list(bundle.acknowledged_addenda),
                        "hold_reasons": list(bundle.hold_reasons),
                    },
                    "created_at": now,
                },
            )
            for cl in bundle.clauses:
                _upsert(
                    conn,
                    _bl_clause,
                    {"scope_id": scope_id, "result_id": result_id, "clause_id": cl.clause_id},
                    {
                        "scope_id": scope_id,
                        "result_id": result_id,
                        "clause_id": cl.clause_id,
                        "record": {
                            "clause_id": cl.clause_id,
                            "document_id": cl.document_id,
                            "locator": dict(cl.locator),
                            "text_hash": cl.text_hash,
                            "atomizer_version": cl.atomizer_version,
                        },
                        "created_at": now,
                    },
                )
            for term in bundle.terms:
                _upsert(
                    conn,
                    _bl_bid_term,
                    {"scope_id": scope_id, "result_id": result_id, "term_id": term.term_id},
                    {
                        "scope_id": scope_id,
                        "result_id": result_id,
                        "term_id": term.term_id,
                        "bidder_id": bundle.bidder_id,
                        "record": {
                            "term_id": term.term_id,
                            "bidder_id": bundle.bidder_id,
                            "taxonomy_code": term.taxonomy_code,
                            "taxonomy_status": term.taxonomy_status,
                            "clause_ids": list(term.clause_ids),
                            "polarity": term.polarity,
                            "fields": term.fields.model_dump(mode="json"),
                            "agreement": str(term.agreement),
                            "evidence_ids": list(term.evidence_ids),
                            "category_tag": term.category_tag,
                        },
                        "created_at": now,
                    },
                )
            if bundle.delivery_claim is not None:
                dc = bundle.delivery_claim
                _upsert(
                    conn,
                    _bl_delivery_claim,
                    {"scope_id": scope_id, "result_id": result_id, "claim_id": dc.claim_id},
                    {
                        "scope_id": scope_id,
                        "result_id": result_id,
                        "claim_id": dc.claim_id,
                        "bidder_id": bundle.bidder_id,
                        "record": {
                            "claim_id": dc.claim_id,
                            "bidder_id": dc.bidder_id,
                            "item_id": dc.item_id,
                            "quantity": dc.quantity,
                            "weeks_low": str(dc.weeks_low),
                            "weeks_high": str(dc.weeks_high),
                            "clock_phrase": dc.clock_phrase,
                            "clock_start": dc.clock_start,
                            "clock_end": dc.clock_end,
                            "firmness": dc.firmness,
                            "quote_date": dc.quote_date.isoformat() if dc.quote_date else None,
                            "valid_until": dc.valid_until.isoformat() if dc.valid_until else None,
                            "delivery_evidence_id": dc.delivery_evidence_id,
                            "clock_phrase_evidence_id": dc.clock_phrase_evidence_id,
                            "evidence_ids": list(dc.evidence_ids),
                            "company_id": dc.company_id,
                        },
                        "created_at": now,
                    },
                )
            for mp in bundle.mappings:
                mid = f"{bundle.bidder_id}:{mp.baseline_line_id}"
                _upsert(
                    conn,
                    _bl_line_mapping,
                    {"scope_id": scope_id, "result_id": result_id, "mapping_id": mid},
                    {
                        "scope_id": scope_id,
                        "result_id": result_id,
                        "mapping_id": mid,
                        "bidder_id": bundle.bidder_id,
                        "baseline_line_id": mp.baseline_line_id,
                        "record": {
                            "baseline_line_id": mp.baseline_line_id,
                            "bidder_id": bundle.bidder_id,
                            "status": mp.status,
                            "bid_line_ids": list(mp.bid_line_ids),
                            "term_ids": list(mp.term_ids),
                            "sweep_log_ref": mp.sweep_log_ref,
                            "agreement": str(mp.agreement),
                        },
                        "created_at": now,
                    },
                )
            for line in bundle.bid_lines:
                _upsert(
                    conn,
                    _bl_bid_line,
                    {"scope_id": scope_id, "result_id": result_id, "bid_line_id": line.bid_line_id},
                    {
                        "scope_id": scope_id,
                        "result_id": result_id,
                        "bid_line_id": line.bid_line_id,
                        "bidder_id": bundle.bidder_id,
                        "baseline_line_id": line.baseline_line_id,
                        "kind": line.kind,
                        "amount": _dec_or_none(line.amount),
                        "currency": line.currency,
                        "record": {
                            "bid_line_id": line.bid_line_id,
                            "bidder_id": line.bidder_id,
                            "kind": line.kind,
                            "amount": str(line.amount),
                            "currency": line.currency,
                            "quantity": str(line.quantity) if line.quantity is not None else None,
                            "unit": line.unit,
                            "baseline_line_id": line.baseline_line_id,
                            "evidence_ids": list(line.evidence_ids),
                        },
                        "created_at": now,
                    },
                )
            for adj in bundle.adjustments:
                _upsert(
                    conn,
                    _bl_adjustment,
                    {"scope_id": scope_id, "result_id": result_id, "adj_id": adj.adj_id},
                    {
                        "scope_id": scope_id,
                        "result_id": result_id,
                        "adj_id": adj.adj_id,
                        "bidder_id": bundle.bidder_id,
                        "baseline_line_id": adj.baseline_line_id,
                        "bucket": adj.bucket,
                        "low": _dec_or_none(adj.low),
                        "high": _dec_or_none(adj.high),
                        "record": {
                            "adj_id": adj.adj_id,
                            "bidder_id": adj.bidder_id,
                            "baseline_line_id": adj.baseline_line_id,
                            "bucket": adj.bucket,
                            "low": str(adj.low) if adj.low is not None else None,
                            "high": str(adj.high) if adj.high is not None else None,
                            "plug_basis": adj.plug_basis,
                            "basis_evidence_ids": list(adj.basis_evidence_ids),
                            "decision_ref": adj.decision_ref,
                            "adds_scope": adj.adds_scope,
                            "computation_id": adj.computation_id,
                        },
                        "created_at": now,
                    },
                )
            if bundle.leveled_range is not None:
                lr = bundle.leveled_range
                _upsert(
                    conn,
                    _bl_leveled_range,
                    {"scope_id": scope_id, "result_id": result_id, "bidder_id": lr.bidder_id},
                    {
                        "scope_id": scope_id,
                        "result_id": result_id,
                        "bidder_id": lr.bidder_id,
                        "base": lr.base,
                        "stated_sum": lr.stated_sum,
                        "est_low": lr.est_low,
                        "est_high": lr.est_high,
                        "low": lr.low,
                        "high": lr.high,
                        "unpriced_count": lr.unpriced_count,
                        "range_open": lr.open,
                        "record": {
                            "bidder_id": lr.bidder_id,
                            "base": str(lr.base),
                            "stated_sum": str(lr.stated_sum),
                            "est_low": str(lr.est_low),
                            "est_high": str(lr.est_high),
                            "low": str(lr.low),
                            "high": str(lr.high),
                            "unpriced_count": lr.unpriced_count,
                            "open": lr.open,
                            "computation_id": lr.computation_id,
                            "currency": lr.currency,
                        },
                        "created_at": now,
                    },
                )
            for cr in bundle.commercial_risks:
                rid = f"{bundle.bidder_id}:{cr.c_code}"
                exp = cr.exposure
                _upsert(
                    conn,
                    _bl_commercial_risk,
                    {"scope_id": scope_id, "result_id": result_id, "risk_id": rid},
                    {
                        "scope_id": scope_id,
                        "result_id": result_id,
                        "risk_id": rid,
                        "bidder_id": bundle.bidder_id,
                        "c_code": cr.c_code,
                        "exposure_low": _dec_or_none(exp.low if exp else None),
                        "exposure_trend": _dec_or_none(exp.trend if exp else None),
                        "exposure_high": _dec_or_none(exp.high if exp else None),
                        "record": {
                            "bidder_id": cr.bidder_id,
                            "c_code": cr.c_code,
                            "severity": cr.severity,
                            "severity_basis": cr.severity_basis,
                            "term_ids": list(cr.term_ids),
                        },
                        "created_at": now,
                    },
                )
            for idx, scr in enumerate(bundle.screens):
                srid = f"{bundle.bidder_id}:{scr.screen_id}:{idx}"
                _upsert(
                    conn,
                    _bl_screen_row,
                    {"scope_id": scope_id, "result_id": result_id, "screen_row_id": srid},
                    {
                        "scope_id": scope_id,
                        "result_id": result_id,
                        "screen_row_id": srid,
                        "bidder_id": bundle.bidder_id,
                        "screen_id": scr.screen_id,
                        "distance_pct": _dec_or_none(scr.distance_pct),
                        "fired": scr.fired,
                        "record": {
                            "screen_id": scr.screen_id,
                            "benchmark_kind": scr.benchmark_kind,
                            "benchmark_n": scr.benchmark_n,
                            "distance_pct": (
                                str(scr.distance_pct) if scr.distance_pct is not None else None
                            ),
                            "threshold": str(scr.threshold),
                            "fired": scr.fired,
                            "skipped": scr.skipped,
                            "baseline_line_id": scr.baseline_line_id,
                        },
                        "created_at": now,
                    },
                )

        await self._store.write(_op)

    def load_bundle(
        self,
        bidder_id: str,
        *,
        result_id: str,
        scope_id: str,
        guard: ScopeGuard,
    ) -> dict[str, Any] | None:
        """Load stored bundle dictionary; price fields redacted unless `guard.price_view`."""
        guard.check(scope_id)
        pv = guard.price_view
        with self._store.read() as conn:
            bid_row = (
                conn.execute(
                    select(_bl_bid).where(
                        and_(
                            _bl_bid.c.scope_id == scope_id,
                            _bl_bid.c.result_id == result_id,
                            _bl_bid.c.bidder_id == bidder_id,
                        )
                    )
                )
                .mappings()
                .first()
            )
            if bid_row is None:
                return None

            line_rows = conn.execute(
                select(_bl_bid_line).where(
                    and_(
                        _bl_bid_line.c.scope_id == scope_id,
                        _bl_bid_line.c.result_id == result_id,
                        _bl_bid_line.c.bidder_id == bidder_id,
                    )
                )
            ).mappings()
            adj_rows = conn.execute(
                select(_bl_adjustment).where(
                    and_(
                        _bl_adjustment.c.scope_id == scope_id,
                        _bl_adjustment.c.result_id == result_id,
                        _bl_adjustment.c.bidder_id == bidder_id,
                    )
                )
            ).mappings()
            range_row = (
                conn.execute(
                    select(_bl_leveled_range).where(
                        and_(
                            _bl_leveled_range.c.scope_id == scope_id,
                            _bl_leveled_range.c.result_id == result_id,
                            _bl_leveled_range.c.bidder_id == bidder_id,
                        )
                    )
                )
                .mappings()
                .first()
            )
            screen_rows = conn.execute(
                select(_bl_screen_row).where(
                    and_(
                        _bl_screen_row.c.scope_id == scope_id,
                        _bl_screen_row.c.result_id == result_id,
                        _bl_screen_row.c.bidder_id == bidder_id,
                    )
                )
            ).mappings()

            bid_lines: list[dict[str, Any]] = []
            for r in line_rows:
                rec = dict(r["record"])
                if not pv:
                    rec["amount"] = REDACTED
                bid_lines.append(rec)

            adjustments: list[dict[str, Any]] = []
            for r in adj_rows:
                rec = dict(r["record"])
                if not pv:
                    rec["low"] = REDACTED
                    rec["high"] = REDACTED
                adjustments.append(rec)

            leveled_range = None
            if range_row is not None:
                rec = dict(range_row["record"])
                if not pv:
                    for key in ("base", "stated_sum", "est_low", "est_high", "low", "high"):
                        rec[key] = REDACTED
                leveled_range = rec

            screens: list[dict[str, Any]] = []
            for r in screen_rows:
                rec = dict(r["record"])
                if not pv and rec.get("distance_pct") is not None:
                    rec["distance_pct"] = REDACTED
                screens.append(rec)

            return {
                "bidder": dict(bid_row["record"]),
                "bid_lines": bid_lines,
                "adjustments": adjustments,
                "leveled_range": leveled_range,
                "screens": screens,
                "price_view": pv,
            }

    def peer_line_stats(
        self,
        baseline_line_id: str,
        exclude_bidder_id: str,
        *,
        package_scope_id: str,
        guard: ScopeGuard,
        result_id: str | None = None,
        min_n: int = 3,
    ) -> PeerStats | SuppressedPeerStats:
        """Read cross-bidder amounts through package aggregate view only (BL-25, n >= 3)."""
        guard.check(package_scope_id)
        if not guard.price_view:
            return SuppressedPeerStats(
                baseline_line_id=baseline_line_id,
                n=0,
                reason="PRICE_VIEW_REQUIRED",
            )
        with self._store.read() as conn:
            conds = [
                _bl_bid_line.c.baseline_line_id == baseline_line_id,
                _bl_bid_line.c.bidder_id != exclude_bidder_id,
                _bl_bid_line.c.amount.is_not(None),
            ]
            if result_id is not None:
                conds.append(_bl_bid_line.c.result_id == result_id)
            rows = conn.execute(
                select(
                    _bl_bid_line.c.bidder_id,
                    _bl_bid_line.c.amount,
                    _bl_bid_line.c.currency,
                ).where(and_(*conds))
            ).all()

        # One aggregate amount per peer bidder (sum if multiple lines map to same baseline line).
        by_bidder: dict[str, Decimal] = {}
        currency = "USD"
        for b_id, amt, ccy in rows:
            if amt is None:
                continue
            val = Decimal(str(amt))
            if val <= 0:
                continue
            currency = str(ccy)
            key = str(b_id)
            by_bidder[key] = by_bidder.get(key, Decimal("0")) + val

        amounts = sorted(by_bidder.values())
        n = len(amounts)
        if n < min_n:
            return SuppressedPeerStats(baseline_line_id=baseline_line_id, n=n, reason="n<3")

        mid = n // 2
        med = amounts[mid] if n % 2 == 1 else (amounts[mid - 1] + amounts[mid]) / Decimal("2")
        log_mean = sum(math.log(float(a)) for a in amounts) / n
        geomean = Decimal(str(round(math.exp(log_mean), 4)))
        return PeerStats(
            baseline_line_id=baseline_line_id,
            n=n,
            median=med,
            geomean=geomean,
            min_amount=amounts[0],
            max_amount=amounts[-1],
            currency=currency,
        )

    async def save_binding(
        self,
        bidder_id: str,
        company_id: str,
        source_finding_id: str,
        *,
        result_id: str,
        scope_id: str,
        guard: ScopeGuard,
    ) -> None:
        guard.check_write(scope_id)
        now = self._clock.now()
        await self._store.write(
            lambda conn: _upsert(
                conn,
                _bl_entity_binding,
                {"scope_id": scope_id, "result_id": result_id, "bidder_id": bidder_id},
                {
                    "scope_id": scope_id,
                    "result_id": result_id,
                    "bidder_id": bidder_id,
                    "company_id": company_id,
                    "source_finding_id": source_finding_id,
                    "record": {
                        "bidder_id": bidder_id,
                        "company_id": company_id,
                        "source_finding_id": source_finding_id,
                    },
                    "created_at": now,
                },
            )
        )

    async def save_result_rows(
        self,
        result_id: str,
        rows: Mapping[str, Sequence[BaseModel | Mapping[str, Any]]],
        *,
        scope_id: str,
        guard: ScopeGuard,
    ) -> None:
        guard.check_write(scope_id)
        now = self._clock.now()

        def _op(conn: Connection) -> None:
            for tname, entries in rows.items():
                if tname not in _RESULT_TABLES:
                    raise KeyError(f"unknown bid_leveling result table: {tname!r}")
                table, key_col = _RESULT_TABLES[tname]
                for entry in entries:
                    data = (
                        entry.model_dump(mode="json")
                        if isinstance(entry, BaseModel)
                        else dict(entry)
                    )
                    key_val = str(data[key_col])
                    values: dict[str, Any] = {
                        "scope_id": scope_id,
                        "result_id": result_id,
                        key_col: key_val,
                        "record": data,
                        "created_at": now,
                    }
                    if tname == "bl_bidder_identity":
                        values["company_id"] = data.get("company_id")
                    elif tname == "bl_clarification_draft":
                        values["bidder_id"] = str(data["bidder_id"])
                        values["text"] = str(data.get("text") or data.get("question_text") or "")
                    _upsert(
                        conn,
                        table,
                        {"scope_id": scope_id, "result_id": result_id, key_col: key_val},
                        values,
                    )

        await self._store.write(_op)
