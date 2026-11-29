"""CompanyRepo write methods (DOC3-vendor_discovery §P.12 Company write-access contract).

Only `amber.specialists.vendor_discovery.mint` and `.redirects` may import this module; the
import-linter contract `company-write-access` (.importlinter) enforces it. Everyone else reads
companies through `CompanyRepo` in `repos/shared.py`. Not re-exported from `amber.core.store`.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import Connection, insert, select, update

from amber.core.store import schema as t
from amber.core.store.engine import Store
from amber.core.store.errors import SchemaInvalid

__all__ = ["CompanyWriter"]


class CompanyWriter:
    def __init__(self, store: Store) -> None:
        self._store = store

    async def mint(
        self,
        *,
        company_id: str,
        legal_name: str,
        created_at: datetime,
        legal_form: str | None = None,
        identity_status: str | None = None,
        entity_status: str | None = None,
        status_observed_at: datetime | None = None,
    ) -> None:
        values = {
            "company_id": company_id,
            "legal_name": legal_name,
            "legal_form": legal_form,
            "identity_status": identity_status,
            "entity_status": entity_status,
            "status_observed_at": status_observed_at,
            "created_at": created_at,
        }
        await self._store.write(lambda conn: conn.execute(insert(t.company).values(**values)))

    async def update_status(
        self,
        company_id: str,
        *,
        identity_status: str | None,
        entity_status: str | None,
        status_observed_at: datetime | None,
    ) -> None:
        stmt = (
            update(t.company)
            .where(t.company.c.company_id == company_id)
            .values(
                identity_status=identity_status,
                entity_status=entity_status,
                status_observed_at=status_observed_at,
            )
        )
        await self._store.write(lambda conn: conn.execute(stmt))

    async def add_identifier(
        self,
        *,
        company_id: str,
        scheme: str,
        jurisdiction: str,
        value: str,
        source_id: str,
        observed_at: datetime,
        evidence_id: str | None = None,
    ) -> None:
        row = {
            "company_id": company_id,
            "scheme": scheme,
            "jurisdiction": jurisdiction,
            "value": value,
            "source_id": source_id,
            "evidence_id": evidence_id,
            "observed_at": observed_at,
        }

        def op(conn: Connection) -> None:
            owner = conn.execute(
                select(t.company_identifier.c.company_id).where(
                    t.company_identifier.c.scheme == scheme,
                    t.company_identifier.c.jurisdiction == jurisdiction,
                    t.company_identifier.c.value == value,
                )
            ).scalar_one_or_none()
            if owner is None:
                conn.execute(insert(t.company_identifier).values(**row))
            elif owner != company_id:
                raise SchemaInvalid(f"identifier {scheme}:{value} already belongs to {owner}")

        await self._store.write(op)

    async def add_alias(
        self, *, company_id: str, alias: str, alias_kind: str, source_evidence_id: str | None
    ) -> None:
        row = {
            "company_id": company_id,
            "alias": alias,
            "alias_kind": alias_kind,
            "source_evidence_id": source_evidence_id,
        }
        await self._store.write(lambda conn: conn.execute(insert(t.company_alias).values(**row)))

    async def add_site(
        self,
        *,
        site_id: str,
        company_id: str,
        kind: str,
        postal_code: str | None = None,
        place: str | None = None,
        lat_deg: float | None = None,
        lon_deg: float | None = None,
        precision_km: float | None = None,
        evidence_id: str | None = None,
    ) -> None:
        row = {
            "site_id": site_id,
            "company_id": company_id,
            "kind": kind,
            "postal_code": postal_code,
            "place": place,
            "lat_deg": lat_deg,
            "lon_deg": lon_deg,
            "precision_km": precision_km,
            "evidence_id": evidence_id,
        }
        await self._store.write(lambda conn: conn.execute(insert(t.company_site).values(**row)))

    async def add_link(
        self,
        *,
        parent_company_id: str,
        child_company_id: str,
        kind: str,
        source_id: str,
        evidence_id: str | None,
    ) -> None:
        row = {
            "parent_company_id": parent_company_id,
            "child_company_id": child_company_id,
            "kind": kind,
            "source_id": source_id,
            "evidence_id": evidence_id,
        }
        await self._store.write(lambda conn: conn.execute(insert(t.company_link).values(**row)))

    async def redirect(
        self,
        *,
        old_company_id: str,
        new_company_ids: Sequence[str],
        kind: str,
        decision_id: str | None,
        at: datetime,
    ) -> None:
        """Merge (one survivor) or split (several successors); the old id is never reused.

        Moving identifiers, aliases, sites and links to the survivor is vendor_discovery's
        decision (DOC3-vendor_discovery §P.12) and is done with the methods above.
        """
        if kind not in ("merge", "split"):
            raise SchemaInvalid(f"redirect kind {kind!r}")
        if kind == "merge" and len(new_company_ids) != 1:
            raise SchemaInvalid("a merge has exactly one survivor")
        if old_company_id in new_company_ids:
            raise SchemaInvalid("a company cannot redirect to itself")
        rows = [
            {
                "old_company_id": old_company_id,
                "new_company_id": new,
                "kind": kind,
                "decision_id": decision_id,
                "at": at,
            }
            for new in new_company_ids
        ]
        await self._store.write(lambda conn: conn.execute(insert(t.company_redirect), rows))
