"""Scoped persistence for product discovery requirements and evidence."""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Literal, cast

from pydantic import Field
from sqlalchemy import Table, column, inspect, select, table
from sqlalchemy.dialects.sqlite import insert

from amber.core.contract import Evidence, Finding, StrictModel
from amber.core.contract.ids import digest26
from amber.core.specialist import FindingEvidenceReader
from amber.core.store import EvidenceRepo, FindingRepo, ScopeGuard, Store

type Record = dict[str, object]

_COMPLIANCE_SET_TABLE = table(
    "compliance_requirement_set",
    column("scope_id"),
    column("requirement_set_id"),
    column("result_id"),
)
_COMPLIANCE_REQ_TABLE = table(
    "compliance_requirement",
    column("scope_id"),
    column("requirement_set_id"),
    column("finding_id"),
)
_FINDING_TABLE = table(
    "finding",
    column("finding_id"),
    column("scope_id"),
    column("type"),
    column("payload"),
)


class ComplianceSetReader:
    """Scope-checked lookup for compliance requirement-set findings and evidence."""

    def __init__(self, store: Store) -> None:
        self._store = store

    def load_set_findings(
        self,
        guard: ScopeGuard,
        requirement_set_id: str,
        *,
        reader: FindingEvidenceReader | None = None,
    ) -> tuple[list[Finding], dict[str, Evidence]]:
        result_ids: list[str] = []
        finding_ids: list[str] = []
        with self._store.read() as conn:
            inspector = inspect(conn)
            if inspector.has_table("compliance_requirement_set"):
                set_rows = list(
                    conn.execute(
                        select(
                            _COMPLIANCE_SET_TABLE.c.scope_id,
                            _COMPLIANCE_SET_TABLE.c.result_id,
                        ).where(_COMPLIANCE_SET_TABLE.c.requirement_set_id == requirement_set_id)
                    ).mappings()
                )
                for row in set_rows:
                    guard.check(str(row["scope_id"]))
                    rid = row["result_id"]
                    if isinstance(rid, str) and rid and rid not in result_ids:
                        result_ids.append(rid)

            if inspector.has_table("compliance_requirement"):
                req_rows = list(
                    conn.execute(
                        select(
                            _COMPLIANCE_REQ_TABLE.c.scope_id,
                            _COMPLIANCE_REQ_TABLE.c.finding_id,
                        ).where(_COMPLIANCE_REQ_TABLE.c.requirement_set_id == requirement_set_id)
                    ).mappings()
                )
                for row in req_rows:
                    guard.check(str(row["scope_id"]))
                    fid = row["finding_id"]
                    if isinstance(fid, str) and fid and fid not in finding_ids:
                        finding_ids.append(fid)

            if not result_ids and not finding_ids and inspector.has_table("finding"):
                raw_rows = list(
                    conn.execute(
                        select(
                            _FINDING_TABLE.c.finding_id,
                            _FINDING_TABLE.c.scope_id,
                            _FINDING_TABLE.c.payload,
                        ).where(_FINDING_TABLE.c.type == "requirement_record")
                    ).mappings()
                )
                for row in raw_rows:
                    payload = row["payload"]
                    if (
                        isinstance(payload, Mapping)
                        and cast("Mapping[str, object]", payload).get("requirement_set_id")
                        == requirement_set_id
                    ):
                        guard.check(str(row["scope_id"]))
                        fid = str(row["finding_id"])
                        if fid not in finding_ids:
                            finding_ids.append(fid)

        finding_repo = FindingRepo(self._store)
        evidence_repo = EvidenceRepo(self._store)
        by_id: dict[str, Finding] = {}
        for result_id in result_ids:
            for finding in finding_repo.for_result(guard, result_id):
                if finding.payload.get("requirement_set_id") == requirement_set_id:
                    by_id.setdefault(finding.finding_id, finding)
        for fid in finding_ids:
            if fid not in by_id:
                by_id[fid] = finding_repo.get(guard, fid)

        evidence_by_id: dict[str, Evidence] = {}
        for finding in by_id.values():
            for eid in finding.evidence_ids:
                if eid in evidence_by_id:
                    continue
                if reader is not None:
                    try:
                        evidence_by_id[eid] = reader.evidence(eid)
                        continue
                    except KeyError:
                        pass
                try:
                    evidence_by_id[eid] = evidence_repo.get(guard, eid)
                except KeyError:
                    continue
        return list(by_id.values()), evidence_by_id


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
