"""Persist scope-checked vendor discovery working state."""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime

from sqlalchemy import Connection, Table, select
from sqlalchemy.dialects.sqlite import insert

from amber.core.contract import StrictModel
from amber.core.contract.tasks.vendor_discovery import EntityRecord
from amber.core.store import CompanyRepo, SchemaInvalid, ScopeGuard, Store, WriteOp

type IdKey = tuple[str, str, str]


class Candidate(StrictModel):
    candidate_id: str
    surface_name: str
    evidence_ids: tuple[str, ...]
    keep: bool
    reason_code: str
    cluster_id: str | None = None


class Lead(StrictModel):
    lead_id: str
    run_id: str
    surface_name: str
    evidence_ids: tuple[str, ...]
    reason_code: str


class ReceiptSeal(StrictModel):
    receipt_id: str
    run_id: str
    request_id: str
    source_id: str
    robots_decision: str
    hmac: str
    created_at: datetime


class VdRepo:
    def __init__(self, store: Store, guard: ScopeGuard, *, tables: Mapping[str, Table]) -> None:
        self._store = store
        self._guard = guard
        self._tables = tables
        self._companies = CompanyRepo(store)

    async def _insert(
        self,
        name: str,
        records: Sequence[Mapping[str, object]],
        *,
        scope_id: str,
    ) -> None:
        self._guard.check_write(scope_id)
        if not records:
            return
        table = self._tables[name]
        statement = insert(table).on_conflict_do_nothing(
            index_elements=list(table.primary_key.columns)
        )
        await self._store.write(
            lambda conn: conn.execute(
                statement,
                [{**record, "scope_id": scope_id} for record in records],
            )
        )

    async def save_candidates(
        self,
        run_id: str,
        cands: Sequence[Candidate],
        *,
        scope_id: str,
        created_at: datetime,
    ) -> None:
        self._guard.check_write(scope_id)
        if not cands:
            return
        table = self._tables["vd_candidate"]
        statement = insert(table)
        statement = statement.on_conflict_do_update(
            index_elements=list(table.primary_key.columns),
            set_={
                name: statement.excluded[name]
                for name in ("listing_json", "keep", "reason_code", "cluster_id")
            },
        )
        await self._store.write(
            lambda conn: conn.execute(
                statement,
                [
                    {
                        "scope_id": scope_id,
                        "run_id": run_id,
                        "candidate_id": candidate.candidate_id,
                        "listing_json": candidate.model_dump(
                            mode="json", include={"surface_name", "evidence_ids"}
                        ),
                        "keep": candidate.keep,
                        "reason_code": candidate.reason_code,
                        "cluster_id": candidate.cluster_id,
                        "created_at": created_at,
                    }
                    for candidate in cands
                ],
            )
        )

    def load_candidates(self, run_id: str, *, scope_id: str) -> list[Candidate]:
        self._guard.check(scope_id)
        table = self._tables["vd_candidate"]
        with self._store.read() as conn:
            rows = conn.execute(
                select(table)
                .where(
                    table.c.scope_id == scope_id,
                    table.c.run_id == run_id,
                )
                .order_by(table.c.candidate_id)
            ).mappings()
            return [
                Candidate.model_validate(
                    {
                        **row["listing_json"],
                        "candidate_id": row["candidate_id"],
                        "keep": row["keep"],
                        "reason_code": row["reason_code"],
                        "cluster_id": row["cluster_id"],
                    }
                )
                for row in rows
            ]

    async def save_leads(self, result_id: str, leads: Sequence[Lead], *, scope_id: str) -> None:
        await self._insert(
            "vd_lead",
            [
                {
                    "result_id": result_id,
                    "run_id": lead.run_id,
                    "lead_id": lead.lead_id,
                    "surface_name": lead.surface_name,
                    "evidence_ids_json": list(lead.evidence_ids),
                    "reason_code": lead.reason_code,
                }
                for lead in leads
            ],
            scope_id=scope_id,
        )

    async def write_seal(self, seal: ReceiptSeal, *, scope_id: str) -> None:
        self._guard.check_write(scope_id)
        table = self._tables["vd_fetch_receipt_seal"]
        values = {**seal.model_dump(), "scope_id": scope_id}

        def write(conn: Connection) -> None:
            previous = (
                conn.execute(select(table).where(table.c.receipt_id == seal.receipt_id))
                .mappings()
                .first()
            )
            if previous is None:
                conn.execute(insert(table).values(**values))
            else:
                saved = dict(previous)
                created = saved["created_at"]
                if isinstance(created, datetime) and created.tzinfo is None:
                    saved["created_at"] = created.replace(tzinfo=UTC)
                if saved != values:
                    raise SchemaInvalid("Receipt seal already exists with a different binding")

        await self._store.write(write)

    def read_seal(self, receipt_id: str, *, scope_id: str) -> ReceiptSeal | None:
        self._guard.check(scope_id)
        table = self._tables["vd_fetch_receipt_seal"]
        with self._store.read() as conn:
            row = (
                conn.execute(
                    select(table).where(
                        table.c.scope_id == scope_id,
                        table.c.receipt_id == receipt_id,
                    )
                )
                .mappings()
                .first()
            )
        return (
            None
            if row is None
            else ReceiptSeal.model_validate(
                {key: value for key, value in row.items() if key != "scope_id"}
            )
        )

    async def save_stated(
        self,
        run_id: str,
        rec: EntityRecord,
        result_id: str,
        *,
        request_id: str,
        scope_id: str,
    ) -> None:
        if rec.record_ref is None:
            raise SchemaInvalid("A stated record must have a stable reference")
        await self._insert(
            "vd_stated_record",
            [
                {
                    "run_id": run_id,
                    "record_ref": rec.record_ref,
                    "request_id": request_id,
                    "surface_name": rec.surface_name,
                    "postal_code": rec.postal_code,
                    "country": rec.country,
                    "domain": rec.domain,
                    "identifiers_json": [item.model_dump(mode="json") for item in rec.identifiers],
                    "source_ref_json": rec.source_ref.model_dump(mode="json"),
                    "result_id": result_id,
                }
            ],
            scope_id=scope_id,
        )

    def load_cursor(self, scope_id: str) -> int:
        self._guard.check(scope_id)
        table = self._tables["vd_pending_decision_cursor"]
        with self._store.read() as conn:
            query = select(table.c.last_decision_seq).where(table.c.scope_id == scope_id)
            return int(conn.execute(query).scalar_one_or_none() or 0)

    def advance_cursor_op(self, scope_id: str, seq: int, *, at: datetime) -> WriteOp[None]:
        self._guard.check_write(scope_id)
        if seq < 0:
            raise SchemaInvalid("A decision sequence cannot be negative")
        table = self._tables["vd_pending_decision_cursor"]
        statement = insert(table).values(scope_id=scope_id, last_decision_seq=seq, updated_at=at)
        statement = statement.on_conflict_do_update(
            index_elements=[table.c.scope_id],
            set_={"last_decision_seq": seq, "updated_at": at},
            where=table.c.last_decision_seq < seq,
        )

        def advance(conn: Connection) -> None:
            conn.execute(statement)

        return advance

    async def advance_cursor(self, scope_id: str, seq: int, *, at: datetime) -> None:
        await self._store.write(self.advance_cursor_op(scope_id, seq, at=at))

    def companies_for_identifiers(self, ids: Sequence[IdKey], *, scope_id: str) -> dict[IdKey, str]:
        self._guard.check(scope_id)
        return {
            key: company_id for key in ids if (company_id := self._companies.by_identifier(*key))
        }
