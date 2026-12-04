"""Store pre-qualification criteria and scoped vendor evidence."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel
from sqlalchemy import Connection, MetaData, RowMapping, Select, Table, select, update
from sqlalchemy.dialects.sqlite import insert

from amber.core.contract.registries import DataClass, ErrorCode
from amber.core.contract.tasks.prequal import VendorScreenSummaryPayload
from amber.core.ports import Clock
from amber.core.store import ScopeGuard, Store, StoreError, TraceBlobRepo

from .domain.criteria_hash import criteria_set_hash
from .models import CriteriaSet

type RecordTable = Literal[
    "prequal_vendor_evidence_record",
    "prequal_coi_policy_line",
    "prequal_safety_year",
    "prequal_emr_record",
    "prequal_surety_letter",
    "prequal_financial_statement",
    "prequal_licence_record",
    "prequal_registry_hit",
]


class PolicyBlocked(StoreError):
    code = ErrorCode.POLICY_BLOCKED


@dataclass(frozen=True)
class StoredVendorScreen:
    result_id: str
    scope_id: str
    screen: VendorScreenSummaryPayload


class PrequalRepo:
    def __init__(
        self,
        store: Store,
        guard: ScopeGuard,
        *,
        tables: Mapping[str, Table],
        blobs: TraceBlobRepo | None = None,
    ) -> None:
        self._store = store
        self._guard = guard
        self._tables = tables
        self._blobs = blobs

    @classmethod
    def for_run(cls, store: Store, guard: ScopeGuard, clock: Clock) -> "PrequalRepo":
        with store.read() as conn:
            tables = MetaData()
            tables.reflect(
                bind=conn,
                only=("prequal_criteria_set", "prequal_criterion", "prequal_vendor_screen"),
                resolve_fks=False,
            )
        return cls(store, guard, tables=tables.tables, blobs=TraceBlobRepo(store, clock))

    def screens_for_results(self, result_ids: Sequence[str]) -> tuple[StoredVendorScreen, ...]:
        table = self._tables["prequal_vendor_screen"]
        query = (
            select(table.c.result_id, table.c.scope_id, table.c.record)
            .where(
                table.c.result_id.in_(result_ids),
                table.c.scope_id.in_(self._guard.scope_ids),
            )
            .order_by(table.c.created_at.desc(), table.c.result_id, table.c.scope_id)
        )
        with self._store.read() as conn:
            return tuple(
                StoredVendorScreen(
                    result_id=row.result_id,
                    scope_id=row.scope_id,
                    screen=VendorScreenSummaryPayload.model_validate(row.record),
                )
                for row in conn.execute(query)
            )

    def _criteria(self, scope_id: str, criteria_set_id: str) -> Select[tuple[Any, ...]]:
        table = self._tables["prequal_criteria_set"]
        return select(table).where(
            table.c.scope_id == scope_id, table.c.criteria_set_id == criteria_set_id
        )

    @staticmethod
    def _decode(row: RowMapping) -> CriteriaSet:
        record = CriteriaSet.model_validate(row["record"])
        return record.model_copy(
            update={
                "frozen_at": row["frozen_at"],
                "hash": row["hash"],
                "first_vendor_read_at": row["first_vendor_read_at"],
            }
        )

    async def save_criteria_set(
        self, cs: CriteriaSet, *, scope_id: str, created_at: datetime
    ) -> None:
        self._guard.check_write(scope_id)
        if cs.frozen_at is not None or cs.hash is not None or cs.first_vendor_read_at is not None:
            raise PolicyBlocked("New criteria must be saved as a draft")
        if any(criterion.criteria_set_id != cs.criteria_set_id for criterion in cs.criteria):
            raise PolicyBlocked("A criterion belongs to a different set")
        sets = self._tables["prequal_criteria_set"]
        criteria = self._tables["prequal_criterion"]
        data = cs.model_dump(mode="json")

        def write(conn: Connection) -> None:
            existing = conn.execute(self._criteria(scope_id, cs.criteria_set_id)).mappings().first()
            if existing is not None:
                if existing["first_vendor_read_at"] is not None:
                    raise PolicyBlocked("Criteria set cannot be edited after first vendor read")
                if criteria_set_hash(self._decode(existing)) != criteria_set_hash(cs):
                    raise PolicyBlocked("Use a new criteria-set version to change the criteria")
                return
            conn.execute(
                insert(sets).values(
                    scope_id=scope_id,
                    criteria_set_id=cs.criteria_set_id,
                    package_id=cs.package_id,
                    version=cs.version,
                    result_id=cs.created_by_result_id,
                    state="draft",
                    record=data,
                    created_at=created_at,
                )
            )
            if cs.criteria:
                conn.execute(
                    insert(criteria),
                    [
                        {
                            "scope_id": scope_id,
                            "result_id": cs.created_by_result_id,
                            "criterion_id": criterion.criterion_id,
                            "record": criterion.model_dump(mode="json"),
                            "created_at": created_at,
                        }
                        for criterion in cs.criteria
                    ],
                )

        await self._store.write(write)

    async def freeze_criteria_set(
        self, criteria_set_id: str, hash_: str, *, scope_id: str, at: datetime
    ) -> None:
        self._guard.check_write(scope_id)
        table = self._tables["prequal_criteria_set"]

        def write(conn: Connection) -> None:
            row = conn.execute(self._criteria(scope_id, criteria_set_id)).mappings().first()
            if row is None or row["state"] == "superseded":
                raise PolicyBlocked("Criteria set is absent or superseded")
            if criteria_set_hash(self._decode(row)) != hash_:
                raise PolicyBlocked("Criteria hash differs from the draft")
            if row["state"] == "draft":
                conn.execute(
                    update(table)
                    .where(
                        table.c.scope_id == scope_id,
                        table.c.criteria_set_id == criteria_set_id,
                    )
                    .values(state="frozen", hash=hash_, frozen_at=at)
                )

        await self._store.write(write)

    def get_frozen_criteria_set(self, criteria_set_id: str, *, scope_id: str) -> CriteriaSet:
        self._guard.check(scope_id)
        with self._store.read() as conn:
            row = conn.execute(self._criteria(scope_id, criteria_set_id)).mappings().first()
        if row is None or row["state"] != "frozen":
            raise PolicyBlocked("A frozen criteria set is required")
        return self._decode(row)

    def latest_frozen_for_package(self, package_id: str, *, scope_id: str) -> CriteriaSet | None:
        self._guard.check(scope_id)
        table = self._tables["prequal_criteria_set"]
        query = (
            select(table)
            .where(
                table.c.scope_id == scope_id,
                table.c.package_id == package_id,
                table.c.state == "frozen",
            )
            .order_by(table.c.version.desc(), table.c.frozen_at.desc(), table.c.criteria_set_id)
            .limit(1)
        )
        with self._store.read() as conn:
            row = conn.execute(query).mappings().first()
        return None if row is None else self._decode(row)

    async def mark_first_vendor_read(
        self, criteria_set_id: str, at: datetime, *, scope_id: str
    ) -> None:
        self._guard.check_write(scope_id)
        table = self._tables["prequal_criteria_set"]

        def write(conn: Connection) -> None:
            row = conn.execute(self._criteria(scope_id, criteria_set_id)).mappings().first()
            if row is None or row["state"] != "frozen":
                raise PolicyBlocked("A frozen criteria set is required")
            if row["first_vendor_read_at"] is None:
                conn.execute(
                    update(table)
                    .where(
                        table.c.scope_id == scope_id,
                        table.c.criteria_set_id == criteria_set_id,
                    )
                    .values(first_vendor_read_at=at)
                )

        await self._store.write(write)

    async def _save(
        self, name: str, rows: Sequence[Mapping[str, object]], *, scope_id: str
    ) -> None:
        self._guard.check_write(scope_id)
        if not rows:
            return
        table = self._tables[name]
        statement = insert(table).on_conflict_do_nothing(
            index_elements=list(table.primary_key.columns)
        )
        await self._store.write(
            lambda conn: conn.execute(statement, [{**row, "scope_id": scope_id} for row in rows])
        )

    def get_prepass(
        self, document_version_hash: str, prepass_version: str, *, scope_id: str
    ) -> object:
        self._guard.check(scope_id)
        table = self._tables["prequal_prepass"]
        with self._store.read() as conn:
            row = conn.execute(
                select(table.c.record).where(
                    table.c.scope_id == scope_id,
                    table.c.document_version_hash == document_version_hash,
                    table.c.prepass_version == prepass_version,
                )
            ).first()
            return None if row is None else row[0]

    async def save_prepass(
        self,
        result: BaseModel,
        *,
        document_version_hash: str,
        prepass_version: str,
        scope_id: str,
        result_id: str,
        created_at: datetime,
    ) -> None:
        await self._save(
            "prequal_prepass",
            [
                {
                    "document_version_hash": document_version_hash,
                    "prepass_version": prepass_version,
                    "record": result.model_dump(mode="json"),
                    "result_id": result_id,
                    "created_at": created_at,
                }
            ],
            scope_id=scope_id,
        )

    async def save_vendor_facts(self, facts: BaseModel, *, scope_id: str) -> str:
        if self._blobs is None:
            raise RuntimeError("A trace-blob repository is required to store vendor facts")
        blob = await self._blobs.put(
            self._guard,
            facts.model_dump_json().encode(),
            scope_id=scope_id,
            data_class=DataClass.VENDOR_CONFIDENTIAL,
        )
        return blob.ref

    def load_vendor_facts[T: BaseModel](
        self,
        result_id: str,
        company_id: str,
        model: type[T],
        *,
        scope_id: str,
    ) -> T:
        self._guard.check(scope_id)
        if self._blobs is None:
            raise RuntimeError("A trace-blob repository is required to read vendor facts")
        table = self._tables["prequal_vendor_screen"]
        with self._store.read() as conn:
            ref = conn.execute(
                select(table.c.facts_ref).where(
                    table.c.scope_id == scope_id,
                    table.c.result_id == result_id,
                    table.c.company_id == company_id,
                )
            ).scalar_one_or_none()
        if ref is None:
            raise KeyError((result_id, company_id))
        return model.model_validate_json(self._blobs.get(self._guard.narrow([scope_id]), str(ref)))

    async def save_vendor_screen(
        self,
        screen: VendorScreenSummaryPayload,
        result_id: str,
        facts_ref: str,
        *,
        scope_id: str,
        created_at: datetime,
    ) -> None:
        await self._save(
            "prequal_vendor_screen",
            [
                {
                    "company_id": screen.company_id,
                    "result_id": result_id,
                    "facts_ref": facts_ref,
                    "record": screen.model_dump(mode="json"),
                    "created_at": created_at,
                }
            ],
            scope_id=scope_id,
        )

    async def save_records(
        self,
        name: RecordTable,
        records: Sequence[tuple[str, str, BaseModel]],
        *,
        result_id: str,
        scope_id: str,
        created_at: datetime,
    ) -> None:
        await self._save(
            name,
            [
                {
                    "record_id": record_id,
                    "company_id": company_id,
                    "result_id": result_id,
                    "record": record.model_dump(mode="json"),
                    "created_at": created_at,
                }
                for record_id, company_id, record in records
            ],
            scope_id=scope_id,
        )
