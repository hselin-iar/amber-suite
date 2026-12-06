"""Scoped repositories: documents, evidence, findings, results, open items, decisions.

Every method takes a `ScopeGuard` (never a bare scope id): reads check the row's scope and
redact price data for a viewer without `price_view`; writes land only in one of the guard's
scopes. A result is saved in one writer transaction with its evidence, findings (values and
evidence links) and open items.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, Row, insert, select, update

from amber.core.contract.decisions import HumanDecision
from amber.core.contract.envelope import Envelope, OpenItem
from amber.core.contract.evidence import Evidence
from amber.core.contract.finding import Finding, Value
from amber.core.contract.registries import DataClass
from amber.core.store import schema as t
from amber.core.store.engine import Store
from amber.core.store.errors import SchemaInvalid, ScopeViolation
from amber.core.store.repos._rows import as_dict
from amber.core.store.scope import ScopeGuard, price_quote_types
from amber.core.store.staleness import output_hash

__all__ = [
    "DecisionRepo",
    "DocumentRecord",
    "DocumentRepo",
    "EvidenceRepo",
    "FindingRepo",
    "OpenItemRepo",
    "ResultRepo",
]

_PRICE = DataClass.PRICE.value


# --- documents ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class DocumentRecord:
    document_id: str
    scope_id: str
    doc_type: str
    version: str | None
    document_version_hash: str
    path: str | None
    page_count: int | None
    provenance: Mapping[str, Any] | None


class DocumentRepo:
    def __init__(self, store: Store) -> None:
        self._store = store

    async def add(self, guard: ScopeGuard, doc: DocumentRecord) -> None:
        guard.check_write(doc.scope_id)
        values = {**doc.__dict__, "provenance": dict(doc.provenance or {})}
        await self._store.write(lambda conn: conn.execute(insert(t.document).values(**values)))

    def get(self, guard: ScopeGuard, document_id: str) -> DocumentRecord:
        with self._store.read() as conn:
            row = conn.execute(
                select(t.document).where(t.document.c.document_id == document_id)
            ).first()
        if row is None:
            raise KeyError(document_id)
        guard.check(row.scope_id)
        return DocumentRecord(**as_dict(row))

    def list(self, guard: ScopeGuard, scope_id: str) -> list[DocumentRecord]:
        guard.check(scope_id)
        q = select(t.document).where(t.document.c.scope_id == scope_id)
        with self._store.read() as conn:
            return [DocumentRecord(**as_dict(r)) for r in conn.execute(q)]


# --- evidence ----------------------------------------------------------------------------------


def _evidence_values(ev: Evidence, scope_id: str) -> dict[str, Any]:
    data = ev.model_dump(mode="json")
    data["retrieved_at"] = ev.retrieved_at
    data["scope_id"] = scope_id
    return data


def _row_evidence(row: Row[Any]) -> Evidence:
    data = as_dict(row)
    data.pop("scope_id")
    return Evidence.model_validate(data)


def _put_evidence(conn: Connection, ev: Evidence, scope_id: str) -> None:
    existing = conn.execute(
        select(t.evidence.c.scope_id, t.evidence.c.content_hash).where(
            t.evidence.c.evidence_id == ev.evidence_id
        )
    ).first()
    if existing is None:
        conn.execute(insert(t.evidence).values(**_evidence_values(ev, scope_id)))
    elif existing.scope_id != scope_id:
        raise SchemaInvalid(f"evidence {ev.evidence_id!r} already belongs to another scope")


class EvidenceRepo:
    def __init__(self, store: Store) -> None:
        self._store = store

    async def add(self, guard: ScopeGuard, scope_id: str, items: Iterable[Evidence]) -> None:
        guard.check_write(scope_id)
        evs = list(items)

        def op(conn: Connection) -> None:
            for ev in evs:
                _put_evidence(conn, ev, scope_id)

        await self._store.write(op)

    def get(self, guard: ScopeGuard, evidence_id: str) -> Evidence:
        with self._store.read() as conn:
            row = conn.execute(
                select(t.evidence).where(t.evidence.c.evidence_id == evidence_id)
            ).first()
            if row is None:
                raise KeyError(evidence_id)
            guard.check(row.scope_id)
            quoted = _price_quoted(conn, [evidence_id])
        return guard.evidence(_row_evidence(row), price_quote=evidence_id in quoted)

    def for_document(self, guard: ScopeGuard, document_id: str) -> list[Evidence]:
        with self._store.read() as conn:
            rows = list(
                conn.execute(select(t.evidence).where(t.evidence.c.document_id == document_id))
            )
            for r in rows:
                guard.check(r.scope_id)
            quoted = _price_quoted(conn, [r.evidence_id for r in rows])
        return [guard.evidence(_row_evidence(r), price_quote=r.evidence_id in quoted) for r in rows]


def _price_quoted(conn: Connection, evidence_ids: list[str]) -> set[str]:
    """Those of `evidence_ids` cited by a finding type whose evidence quotes are prices."""
    types = price_quote_types()
    if not types or not evidence_ids:
        return set()
    q = (
        select(t.finding_evidence.c.evidence_id)
        .join(t.finding, t.finding.c.finding_id == t.finding_evidence.c.finding_id)
        .where(t.finding_evidence.c.evidence_id.in_(evidence_ids), t.finding.c.type.in_(types))
    )
    return set(conn.execute(q).scalars())


# --- findings ----------------------------------------------------------------------------------

_FINDING_COLUMNS = (
    "finding_id",
    "subject_key",
    "type",
    "statement",
    "severity",
    "confidence",
    "reviewer_role",
    "target_finding_ids",
    "dispute_state",
    "check_status",
    "freshness",
    "payload",
)


def _put_finding(
    conn: Connection, f: Finding, *, result_id: str, scope_id: str, specialist: str
) -> None:
    data = f.model_dump(mode="json")
    values = {k: data[k] for k in _FINDING_COLUMNS}
    values.update(result_id=result_id, scope_id=scope_id, specialist=specialist)
    existing = conn.execute(
        select(t.finding.c.scope_id).where(t.finding.c.finding_id == f.finding_id)
    ).first()
    if existing is None:
        conn.execute(insert(t.finding).values(**values, output_hash=output_hash(f)))
    elif existing.scope_id != scope_id:
        raise SchemaInvalid(f"finding {f.finding_id!r} already belongs to another scope")
    else:
        # Re-save of a known finding (a recompute): the coordinator owns dispute_state and
        # check_status, and staleness owns freshness and output_hash (`recomputed`), so none
        # of them is overwritten here, whatever order the shell calls save and recomputed in.
        for owned in ("dispute_state", "check_status", "freshness"):
            values.pop(owned)
        conn.execute(
            update(t.finding).where(t.finding.c.finding_id == f.finding_id).values(**values)
        )
        conn.execute(t.finding_value.delete().where(t.finding_value.c.finding_id == f.finding_id))
        conn.execute(
            t.finding_evidence.delete().where(t.finding_evidence.c.finding_id == f.finding_id)
        )
    if f.values:
        conn.execute(
            insert(t.finding_value),
            [
                {
                    "finding_id": f.finding_id,
                    "idx": i,
                    **v.model_dump(mode="json"),
                    "as_of": v.as_of,
                }
                for i, v in enumerate(f.values)
            ],
        )
    if f.evidence_ids:
        conn.execute(
            insert(t.finding_evidence),
            [
                {"finding_id": f.finding_id, "evidence_id": e, "idx": i}
                for i, e in enumerate(dict.fromkeys(f.evidence_ids))
            ],
        )


def _load_finding(conn: Connection, row: Row[Any]) -> tuple[Finding, bool]:
    """The finding and whether it cites price evidence."""
    fid = row.finding_id
    values = [
        Value.model_validate(
            {k: v for k, v in as_dict(r).items() if k not in ("finding_id", "idx")}
        )
        for r in conn.execute(
            select(t.finding_value)
            .where(t.finding_value.c.finding_id == fid)
            .order_by(t.finding_value.c.idx)
        )
    ]
    links = list(
        conn.execute(
            select(t.finding_evidence.c.evidence_id, t.evidence.c.data_class)
            .join(t.evidence, t.evidence.c.evidence_id == t.finding_evidence.c.evidence_id)
            .where(t.finding_evidence.c.finding_id == fid)
            .order_by(t.finding_evidence.c.idx)
        )
    )
    data = {k: getattr(row, k) for k in _FINDING_COLUMNS}
    finding = Finding.model_validate(
        {**data, "values": values, "evidence_ids": [link.evidence_id for link in links]}
    )
    cited = {link.evidence_id for link in links}.union(*(v.evidence_ids for v in values))
    priced = conn.execute(
        select(t.evidence.c.evidence_id).where(
            t.evidence.c.evidence_id.in_(cited), t.evidence.c.data_class == _PRICE
        )
    ).first()
    return finding, priced is not None


class FindingRepo:
    def __init__(self, store: Store) -> None:
        self._store = store

    def get(self, guard: ScopeGuard, finding_id: str) -> Finding:
        with self._store.read() as conn:
            row = conn.execute(
                select(t.finding).where(t.finding.c.finding_id == finding_id)
            ).first()
            if row is None:
                raise KeyError(finding_id)
            guard.check(row.scope_id)
            finding, cites_price = _load_finding(conn, row)
        return guard.finding(finding, cites_price=cites_price)

    def for_result(self, guard: ScopeGuard, result_id: str) -> list[Finding]:
        with self._store.read() as conn:
            rows = list(conn.execute(select(t.finding).where(t.finding.c.result_id == result_id)))
            for r in rows:
                guard.check(r.scope_id)
            loaded = [_load_finding(conn, r) for r in rows]
        return [guard.finding(f, cites_price=p) for f, p in loaded]

    def stale(self, guard: ScopeGuard) -> list[str]:
        q = select(t.finding.c.finding_id).where(t.finding.c.freshness == "stale")
        if not guard.system:
            q = q.where(t.finding.c.scope_id.in_(guard.scope_ids))
        with self._store.read() as conn:
            return list(conn.execute(q.order_by(t.finding.c.finding_id)).scalars())

    async def set_dispute_state(self, guard: ScopeGuard, finding_id: str, state: str) -> None:
        """Coordinator-written only (CR-reviewer-03)."""
        await self._update(guard, finding_id, dispute_state=state)

    async def set_check_status(self, guard: ScopeGuard, finding_id: str, status: str) -> None:
        """Coordinator link of a compliance result (CR product_discovery-02)."""
        await self._update(guard, finding_id, check_status=status)

    async def _update(self, guard: ScopeGuard, finding_id: str, **values: str) -> None:
        def op(conn: Connection) -> None:
            scope_id = conn.execute(
                select(t.finding.c.scope_id).where(t.finding.c.finding_id == finding_id)
            ).scalar_one_or_none()
            if scope_id is None:
                raise KeyError(finding_id)
            guard.check_write(scope_id)
            conn.execute(
                update(t.finding).where(t.finding.c.finding_id == finding_id).values(**values)
            )

        await self._store.write(op)


# --- results -----------------------------------------------------------------------------------


def _open_item_values(o: OpenItem, result_id: str, scope_id: str) -> dict[str, Any]:
    data = o.model_dump(mode="json")
    data.update(result_id=result_id, scope_id=scope_id, deadline=o.deadline, state="open")
    return data


class ResultRepo:
    def __init__(self, store: Store) -> None:
        self._store = store

    async def save(self, guard: ScopeGuard, scope_id: str, envelope: Envelope) -> None:
        guard.check_write(scope_id)
        env = envelope

        def op(conn: Connection) -> None:
            conn.execute(
                insert(t.result).values(
                    result_id=env.result_id,
                    request_id=env.request_id,
                    correlation_id=env.correlation_id,
                    specialist=env.specialist.id,
                    scope_id=scope_id,
                    status=env.status,
                    envelope=env.model_dump(mode="json"),
                    model_runtime=None
                    if env.model_runtime is None
                    else env.model_runtime.model_dump(mode="json"),
                    run=env.run.model_dump(mode="json"),
                    created_at=env.created_at,
                    valid_until=env.valid_until,
                )
            )
            for ev in env.evidence:
                _put_evidence(conn, ev, scope_id)
            for f in env.findings:
                _put_finding(
                    conn,
                    f,
                    result_id=env.result_id,
                    scope_id=scope_id,
                    specialist=env.specialist.id,
                )
            for o in env.open_items:
                conn.execute(
                    insert(t.open_item).values(**_open_item_values(o, env.result_id, scope_id))
                )

        await self._store.write(op)

    def get(self, guard: ScopeGuard, result_id: str) -> Envelope:
        with self._store.read() as conn:
            row = conn.execute(select(t.result).where(t.result.c.result_id == result_id)).first()
        if row is None:
            raise KeyError(result_id)
        guard.check(row.scope_id)
        return redact_envelope(guard, Envelope.model_validate(row.envelope))

    def stored_by_ref(
        self, guard: ScopeGuard, *, request_id: str | None = None, correlation_id: str | None = None
    ) -> list[tuple[str, str, dict[str, Any]]]:
        """Audit scan only (system guard): `(result_id, scope_id, stored envelope JSON)` of one
        request or correlation id, unredacted and unvalidated, so a scanner sees every byte."""
        if not guard.system:
            raise ScopeViolation("stored envelopes are readable under system scope only")
        if (request_id is None) == (correlation_id is None):
            raise ValueError("give exactly one of request_id, correlation_id")
        col, value = (
            (t.result.c.request_id, request_id)
            if request_id is not None
            else (t.result.c.correlation_id, correlation_id)
        )
        q = select(t.result).where(col == value).order_by(t.result.c.result_id)
        with self._store.read() as conn:
            return [(r.result_id, r.scope_id, dict(r.envelope)) for r in conn.execute(q)]


def redact_envelope(guard: ScopeGuard, env: Envelope) -> Envelope:
    """The envelope as a viewer without `price_view` may see it (the store serializer)."""
    if guard.price_view:
        return env
    price_ids = {e.evidence_id for e in env.evidence if e.data_class == _PRICE}
    findings = [
        guard.finding(
            f,
            cites_price=bool(
                price_ids & {*f.evidence_ids, *(e for v in f.values for e in v.evidence_ids)}
            ),
        )
        for f in env.findings
    ]
    types = price_quote_types()
    quoted = {e for f in env.findings if f.type in types for e in f.evidence_ids}
    evidence = [guard.evidence(e, price_quote=e.evidence_id in quoted) for e in env.evidence]
    return env.model_copy(update={"findings": findings, "evidence": evidence})


# --- open items --------------------------------------------------------------------------------


class OpenItemRepo:
    def __init__(self, store: Store) -> None:
        self._store = store

    def open_items(self, guard: ScopeGuard) -> list[OpenItem]:
        q = select(t.open_item).where(t.open_item.c.state == "open")
        if not guard.system:
            q = q.where(t.open_item.c.scope_id.in_(guard.scope_ids))
        with self._store.read() as conn:
            rows = conn.execute(q.order_by(t.open_item.c.deadline, t.open_item.c.open_item_id))
            return [OpenItem.model_validate(as_dict(r)) for r in rows]

    async def set_state(self, guard: ScopeGuard, open_item_id: str, state: str) -> None:
        if state not in ("open", "answered", "withdrawn"):
            raise SchemaInvalid(f"open item state {state!r}")

        def op(conn: Connection) -> None:
            scope_id = conn.execute(
                select(t.open_item.c.scope_id).where(t.open_item.c.open_item_id == open_item_id)
            ).scalar_one_or_none()
            if scope_id is None:
                raise KeyError(open_item_id)
            guard.check_write(scope_id)
            conn.execute(
                update(t.open_item)
                .where(t.open_item.c.open_item_id == open_item_id)
                .values(state=state)
            )

        await self._store.write(op)


# --- human decisions (append-only) -------------------------------------------------------------


class DecisionRepo:
    """Append-only: no update or delete here, and triggers abort both in the database."""

    def __init__(self, store: Store) -> None:
        self._store = store

    async def append(self, guard: ScopeGuard, scope_id: str, decision: HumanDecision) -> None:
        guard.check_write(scope_id)
        values = decision.model_dump(mode="json")
        values.update(scope_id=scope_id, decided_at=decision.decided_at)
        await self._store.write(
            lambda conn: conn.execute(insert(t.human_decision).values(**values))
        )

    def for_subject(self, guard: ScopeGuard, subject_ref: str) -> list[HumanDecision]:
        q = select(t.human_decision).where(t.human_decision.c.subject_ref == subject_ref)
        if not guard.system:
            q = q.where(t.human_decision.c.scope_id.in_(guard.scope_ids))
        with self._store.read() as conn:
            rows = conn.execute(q.order_by(t.human_decision.c.decided_at))
            return [
                HumanDecision.model_validate(
                    {k: v for k, v in as_dict(r).items() if k != "scope_id"}
                )
                for r in rows
            ]
