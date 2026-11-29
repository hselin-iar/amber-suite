"""Scoped persistence for product discovery requirements and evidence."""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Literal

from pydantic import Field
from sqlalchemy import Table, select
from sqlalchemy.dialects.sqlite import insert

from amber.core.contract import StrictModel
from amber.core.contract.ids import digest26
from amber.core.store import ScopeGuard, Store

type Record = dict[str, object]


class SearchTraceRec(StrictModel):
    run_id: str
    query_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    query_fields: tuple[Literal["class_term", "features", "makers", "models"], ...]
    provider: Literal["snapshot", "brave"]
    result_count: int = Field(ge=0)
    receipt_ids: tuple[str, ...]


class ProductDiscoveryRepo:
    def __init__(
        self, store: Store, guard: ScopeGuard, *, result_id: str, tables: Mapping[str, Table]
    ) -> None:
        self._store = store
        self._guard = guard
        self._result_id = result_id
        self._tables = tables

    async def _save(
        self,
        table: Table,
        records: Sequence[Mapping[str, object]],
        *,
        scope_id: str,
        created_at: datetime,
    ) -> None:
        self._guard.check_write(scope_id)
        if not records:
            return
        rows = [
            {**record, "scope_id": scope_id, "result_id": self._result_id, "created_at": created_at}
            for record in records
        ]
        statement = insert(table).on_conflict_do_nothing(
            index_elements=list(table.primary_key.columns)
        )
        await self._store.write(lambda conn: conn.execute(statement, rows))

    async def save_requirements(
        self, records: Sequence[Mapping[str, object]], *, scope_id: str, created_at: datetime
    ) -> None:
        await self._save(
            self._tables["pd_requirement"],
            records,
            scope_id=scope_id,
            created_at=created_at,
        )

    async def save_clause(
        self, record: Mapping[str, object], *, scope_id: str, created_at: datetime
    ) -> None:
        await self._save(
            self._tables["pd_clause"], [record], scope_id=scope_id, created_at=created_at
        )

    async def save_gate_report(
        self, record: Mapping[str, object], *, scope_id: str, created_at: datetime
    ) -> str:
        report_id = digest26([self._result_id, record])
        await self._save(
            self._tables["pd_gate_report"],
            [{**record, "gate_report_id": report_id}],
            scope_id=scope_id,
            created_at=created_at,
        )
        return report_id

    async def save_candidate(
        self, record: Mapping[str, object], *, scope_id: str, created_at: datetime
    ) -> None:
        await self._save(
            self._tables["pd_candidate"],
            [record],
            scope_id=scope_id,
            created_at=created_at,
        )

    async def save_values(
        self, records: Sequence[Mapping[str, object]], *, scope_id: str, created_at: datetime
    ) -> None:
        await self._save(
            self._tables["pd_value"], records, scope_id=scope_id, created_at=created_at
        )

    async def save_cells(
        self, records: Sequence[Mapping[str, object]], *, scope_id: str, created_at: datetime
    ) -> None:
        await self._save(self._tables["pd_cell"], records, scope_id=scope_id, created_at=created_at)

    async def save_search_trace(
        self, trace: SearchTraceRec, *, scope_id: str, created_at: datetime
    ) -> None:
        fields = trace.model_dump(mode="json")
        record: Record = {
            "trace_id": digest26([fields, created_at.isoformat()]),
            "run_id": trace.run_id,
            "query_hash": trace.query_hash,
            "query_fields_json": list(trace.query_fields),
            "provider": trace.provider,
            "result_count": trace.result_count,
            "receipt_ids_json": list(trace.receipt_ids),
        }
        await self._save(
            self._tables["pd_search_trace"],
            [record],
            scope_id=scope_id,
            created_at=created_at,
        )

    def load_search_traces(self, run_id: str, *, scope_id: str) -> list[SearchTraceRec]:
        self._guard.check(scope_id)
        table = self._tables["pd_search_trace"]
        query = (
            select(table)
            .where(table.c.scope_id == scope_id, table.c.run_id == run_id)
            .order_by(table.c.created_at, table.c.trace_id)
        )
        with self._store.read() as conn:
            return [
                SearchTraceRec.model_validate(
                    {
                        "run_id": row["run_id"],
                        "query_hash": row["query_hash"],
                        "query_fields": row["query_fields_json"],
                        "provider": row["provider"],
                        "result_count": row["result_count"],
                        "receipt_ids": row["receipt_ids_json"],
                    }
                )
                for row in conn.execute(query).mappings()
            ]

    def load_requirements(self, requirement_set_id: str, *, scope_id: str) -> list[Record]:
        self._guard.check(scope_id)
        table = self._tables["pd_requirement"]
        query = (
            select(table)
            .where(table.c.scope_id == scope_id, table.c.requirement_set_id == requirement_set_id)
            .order_by(table.c.requirement_id)
        )
        with self._store.read() as conn:
            return [dict(row) for row in conn.execute(query).mappings()]

    def load_candidate_by_product(self, product_id: str, *, scope_id: str) -> Record | None:
        self._guard.check(scope_id)
        table = self._tables["pd_candidate"]
        query = (
            select(table)
            .where(
                table.c.scope_id == scope_id,
                table.c.product_id == product_id,
                table.c.released.is_(True),
            )
            .order_by(table.c.created_at.desc(), table.c.result_id, table.c.candidate_ref)
            .limit(1)
        )
        with self._store.read() as conn:
            row = conn.execute(query).mappings().first()
            return dict(row) if row is not None else None
