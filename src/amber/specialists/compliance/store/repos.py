"""Scoped persistence repositories for spec & submittal compliance (DOC3 §P.5, §P.13 row 5)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Literal, cast

from sqlalchemy import Connection, RowMapping, Table, select, update
from sqlalchemy.dialects.sqlite import insert

from amber.core.contract import EquipmentClass, StrictModel
from amber.core.store import ScopeGuard, Store
from amber.specialists.compliance.models import (
    ClaimRecord,
    DeclarationDraft,
    RequirementRecord,
)
from amber.specialists.compliance.store.tables import COMPLIANCE_TABLES

__all__ = [
    "ClaimRepo",
    "DeclarationRepo",
    "RequirementRepo",
    "RequirementSetRec",
    "RequirementSetRepo",
]

FreshnessState = Literal["fresh", "stale"]


class RequirementSetRec(StrictModel):
    requirement_set_id: str
    result_id: str
    source_doc_hashes: dict[str, str]
    precedence_hash: str
    dictionary_version: str
    rule_pack_version: str
    equipment_class: EquipmentClass
    item_id: str | None = None
    freshness: FreshnessState = "fresh"
    created_at: datetime


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _bind_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        raise ValueError("naive datetime refused by compliance repo; pass aware ctx.clock time")
    return dt.astimezone(UTC).replace(tzinfo=None)


class RequirementSetRepo:
    """Scoped CRUD for `compliance_requirement_set`."""

    def __init__(self, store: Store, *, tables: Mapping[str, Table] | None = None) -> None:
        self._store = store
        self._table = (tables or COMPLIANCE_TABLES)["compliance_requirement_set"]

    async def save(self, rec: RequirementSetRec, *, guard: ScopeGuard, scope_id: str) -> None:
        guard.check_write(scope_id)
        stmt = (
            insert(self._table)
            .values(
                scope_id=scope_id,
                requirement_set_id=rec.requirement_set_id,
                result_id=rec.result_id,
                source_doc_hashes=dict(rec.source_doc_hashes),
                precedence_hash=rec.precedence_hash,
                dictionary_version=rec.dictionary_version,
                rule_pack_version=rec.rule_pack_version,
                equipment_class=rec.equipment_class,
                item_id=rec.item_id,
                freshness=rec.freshness,
                created_at=_bind_utc(rec.created_at),
            )
            .on_conflict_do_nothing(index_elements=["scope_id", "requirement_set_id"])
        )
        await self._store.write(lambda conn: conn.execute(stmt))

    def get(
        self, guard: ScopeGuard, scope_id: str, requirement_set_id: str
    ) -> RequirementSetRec | None:
        guard.check(scope_id)
        t = self._table
        with self._store.read() as conn:
            row = (
                conn.execute(
                    select(t).where(
                        t.c.scope_id == scope_id,
                        t.c.requirement_set_id == requirement_set_id,
                    )
                )
                .mappings()
                .first()
            )
        if row is None:
            return None
        return _row_to_set(row)

    def find_in_scopes(
        self, guard: ScopeGuard, scope_ids: Sequence[str], requirement_set_id: str
    ) -> tuple[str, RequirementSetRec] | None:
        for sid in sorted(set(scope_ids)):
            found = self.get(guard, sid, requirement_set_id)
            if found is not None:
                return sid, found
        return None

    async def set_freshness(
        self,
        guard: ScopeGuard,
        scope_id: str,
        requirement_set_id: str,
        freshness: FreshnessState,
    ) -> None:
        guard.check_write(scope_id)
        t = self._table
        stmt = (
            update(t)
            .where(t.c.scope_id == scope_id, t.c.requirement_set_id == requirement_set_id)
            .values(freshness=freshness)
        )
        await self._store.write(lambda conn: conn.execute(stmt))


def _row_to_set(row: RowMapping | Mapping[str, object]) -> RequirementSetRec:
    raw_hashes = cast(dict[str, str], row["source_doc_hashes"])
    raw_dt = cast(datetime, row["created_at"])
    return RequirementSetRec(
        requirement_set_id=str(row["requirement_set_id"]),
        result_id=str(row["result_id"]),
        source_doc_hashes={str(k): str(v) for k, v in raw_hashes.items()},
        precedence_hash=str(row["precedence_hash"]),
        dictionary_version=str(row["dictionary_version"]),
        rule_pack_version=str(row["rule_pack_version"]),
        equipment_class=cast(EquipmentClass, str(row["equipment_class"])),
        item_id=str(row["item_id"]) if row["item_id"] is not None else None,
        freshness=cast(FreshnessState, str(row["freshness"])),
        created_at=_ensure_utc(raw_dt),
    )


class RequirementRepo:
    """Scoped CRUD for `compliance_requirement`."""

    def __init__(self, store: Store, *, tables: Mapping[str, Table] | None = None) -> None:
        self._store = store
        self._table = (tables or COMPLIANCE_TABLES)["compliance_requirement"]

    async def save_many(
        self,
        guard: ScopeGuard,
        scope_id: str,
        rows: Sequence[RequirementRecord],
        *,
        finding_ids: Mapping[str, str] | None = None,
    ) -> None:
        guard.check_write(scope_id)
        if not rows:
            return
        fmap = finding_ids or {}
        payloads = [
            {
                "scope_id": scope_id,
                "requirement_set_id": rec.requirement_set_id,
                "requirement_id": rec.requirement_id,
                "finding_id": fmap.get(rec.requirement_id),
                "record": rec.model_dump(mode="json"),
                "status": rec.status,
                "safety_class": rec.safety_class,
                "must_check": rec.must_check,
                "parameter": rec.draft.parameter,
                "section": rec.draft.section,
                "article": rec.draft.article,
            }
            for rec in rows
        ]
        stmt = insert(self._table).on_conflict_do_nothing(
            index_elements=["scope_id", "requirement_set_id", "requirement_id"]
        )
        await self._store.write(lambda conn: conn.execute(stmt, payloads))

    def list_for_set(
        self, guard: ScopeGuard, scope_id: str, requirement_set_id: str
    ) -> list[RequirementRecord]:
        guard.check(scope_id)
        t = self._table
        with self._store.read() as conn:
            rows = (
                conn.execute(
                    select(t)
                    .where(
                        t.c.scope_id == scope_id,
                        t.c.requirement_set_id == requirement_set_id,
                    )
                    .order_by(t.c.requirement_id)
                )
                .mappings()
                .all()
            )
        return [RequirementRecord.model_validate(row["record"]) for row in rows]

    def finding_ids_for_set(
        self, guard: ScopeGuard, scope_id: str, requirement_set_id: str
    ) -> dict[str, str]:
        guard.check(scope_id)
        t = self._table
        with self._store.read() as conn:
            rows = conn.execute(
                select(t.c.requirement_id, t.c.finding_id).where(
                    t.c.scope_id == scope_id,
                    t.c.requirement_set_id == requirement_set_id,
                    t.c.finding_id.is_not(None),
                )
            ).all()
        return {str(r[0]): str(r[1]) for r in rows if r[1] is not None}


class ClaimRepo:
    """Scoped CRUD for `compliance_claim`."""

    def __init__(self, store: Store, *, tables: Mapping[str, Table] | None = None) -> None:
        self._store = store
        self._table = (tables or COMPLIANCE_TABLES)["compliance_claim"]

    async def save_many(
        self,
        guard: ScopeGuard,
        scope_id: str,
        result_id: str,
        doc_hashes: Mapping[str, str],
        rows: Sequence[ClaimRecord],
        *,
        finding_ids: Mapping[str, str] | None = None,
    ) -> None:
        guard.check_write(scope_id)
        if not rows:
            return
        fmap = finding_ids or {}
        payloads = [
            {
                "scope_id": scope_id,
                "claim_id": rec.claim_id,
                "result_id": result_id,
                "document_id": rec.draft.document_id,
                "document_version_hash": doc_hashes.get(rec.draft.document_id, ""),
                "finding_id": fmap.get(rec.claim_id),
                "record": rec.model_dump(mode="json"),
                "admissible": rec.admissible,
                "unverified": rec.unverified,
                "agreement": float(rec.agreement),
            }
            for rec in rows
        ]
        stmt = insert(self._table).on_conflict_do_nothing(index_elements=["scope_id", "claim_id"])

        def write(conn: Connection) -> None:
            conn.execute(stmt, payloads)

        await self._store.write(write)

    def list_for_result(
        self, guard: ScopeGuard, scope_id: str, result_id: str
    ) -> list[ClaimRecord]:
        guard.check(scope_id)
        t = self._table
        with self._store.read() as conn:
            rows = (
                conn.execute(
                    select(t)
                    .where(t.c.scope_id == scope_id, t.c.result_id == result_id)
                    .order_by(t.c.claim_id)
                )
                .mappings()
                .all()
            )
        return [ClaimRecord.model_validate(row["record"]) for row in rows]

    def list_for_document(
        self, guard: ScopeGuard, scope_id: str, document_id: str
    ) -> list[ClaimRecord]:
        guard.check(scope_id)
        t = self._table
        with self._store.read() as conn:
            rows = (
                conn.execute(
                    select(t)
                    .where(t.c.scope_id == scope_id, t.c.document_id == document_id)
                    .order_by(t.c.claim_id)
                )
                .mappings()
                .all()
            )
        return [ClaimRecord.model_validate(row["record"]) for row in rows]


class DeclarationRepo:
    """Scoped CRUD for `compliance_declaration`."""

    def __init__(self, store: Store, *, tables: Mapping[str, Table] | None = None) -> None:
        self._store = store
        self._table = (tables or COMPLIANCE_TABLES)["compliance_declaration"]

    async def save_many(
        self,
        guard: ScopeGuard,
        scope_id: str,
        result_id: str,
        rows: Mapping[str, DeclarationDraft],
    ) -> None:
        guard.check_write(scope_id)
        if not rows:
            return
        payloads = [
            {
                "scope_id": scope_id,
                "declaration_id": decl_id,
                "result_id": result_id,
                "document_id": draft.document_id,
                "mapping_basis": draft.mapping_basis,
                "requirement_ids": list(draft.requirement_ids),
            }
            for decl_id, draft in sorted(rows.items())
        ]
        stmt = insert(self._table).on_conflict_do_nothing(
            index_elements=["scope_id", "declaration_id"]
        )
        await self._store.write(lambda conn: conn.execute(stmt, payloads))

    def list_for_result(
        self, guard: ScopeGuard, scope_id: str, result_id: str
    ) -> dict[str, tuple[str, DeclarationDraft]]:
        guard.check(scope_id)
        t = self._table
        with self._store.read() as conn:
            rows = (
                conn.execute(
                    select(t)
                    .where(t.c.scope_id == scope_id, t.c.result_id == result_id)
                    .order_by(t.c.declaration_id)
                )
                .mappings()
                .all()
            )
        out: dict[str, tuple[str, DeclarationDraft]] = {}
        for row in rows:
            out[str(row["declaration_id"])] = (
                str(row["document_id"]),
                DeclarationDraft(
                    document_id=str(row["document_id"]),
                    evidence_id=f"DECL-{row['declaration_id']}",
                    requirement_ids=[str(r) for r in cast(list[str], row["requirement_ids"])],
                    mapping_basis=cast(str, row["mapping_basis"]),  # type: ignore[arg-type]
                ),
            )
        return out
