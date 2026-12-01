"""Plan company identity writes without combining existing companies."""

from base64 import b32encode
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from typing import Literal

from sqlalchemy import Connection

from amber.core.contract import CheckRun
from amber.core.contract.tasks.vendor_discovery import IdentityStatus
from amber.core.store import CompanyRepo, Store
from amber.core.store.repos.company_write import CompanyWriter

type IdKey = tuple[str, str, str]

_SCHEME_ORDER = {"SOS": 0, "LEI": 1, "UEI": 2, "LICENCE": 3}


@dataclass(frozen=True)
class MintPlan:
    company_id: str
    create: bool
    add_identifiers: tuple[IdKey, ...]
    collision_extended: bool = False

    @property
    def collision_check(self) -> CheckRun | None:
        if not self.collision_extended:
            return None
        return CheckRun(
            check_id="VD-MINT-COLLISION",
            result="pass",
            location=self.company_id,
            message="Extended the company ID after a collision.",
        )


@dataclass(frozen=True)
class MintBlocked:
    reason: Literal[
        "identity_unverified",
        "identifier_missing",
        "split_ambiguous",
        "possible_duplicate",
        "id_collision",
    ]
    company_ids: tuple[str, ...] = ()


def plan_mint(
    identity: IdentityStatus,
    verified_ids: Sequence[IdKey],
    *,
    unresolved_match: bool,
    lookup: Callable[[IdKey], str | None],
    resolve_id: Callable[[str], list[str]],
    exists: Callable[[str], bool],
) -> MintPlan | MintBlocked:
    if unresolved_match or identity not in (
        IdentityStatus.REGISTRY_MATCHED,
        IdentityStatus.MULTI_SOURCE_CONFIRMED,
    ):
        return MintBlocked("identity_unverified")
    ids = tuple(
        sorted(
            set(verified_ids), key=lambda key: (_SCHEME_ORDER.get(key[0], len(_SCHEME_ORDER)), key)
        )
    )
    if not ids or ids[0][0] not in _SCHEME_ORDER:
        return MintBlocked("identifier_missing")
    owners: set[str] = set()
    missing: list[IdKey] = []
    for key in ids:
        owner = lookup(key)
        if owner is None:
            missing.append(key)
            continue
        live = resolve_id(owner)
        if len(live) != 1:
            return MintBlocked("split_ambiguous", tuple(sorted(live)))
        owners.add(live[0])
    if len(owners) > 1:
        return MintBlocked("possible_duplicate", tuple(sorted(owners)))
    if owners:
        return MintPlan(next(iter(owners)), False, tuple(missing))
    digest = b32encode(sha256(":".join(ids[0]).encode()).digest()).decode("ascii")
    short = "CMP-" + digest[:12]
    if not exists(short):
        return MintPlan(short, True, ids)
    long = "CMP-" + digest[:16]
    if exists(long):
        return MintBlocked("id_collision")
    return MintPlan(long, True, ids, collision_extended=True)


class CompanyMinter:
    """Mint or reuse a company after its identifiers have been verified."""

    def __init__(self, store: Store) -> None:
        self._store = store
        self._companies = CompanyRepo(store)

    def _reserved(self, company_id: str) -> bool:
        return self._companies.get(company_id) is not None or self._companies.resolve_id(
            company_id
        ) != [company_id]

    async def mint_or_reuse(
        self,
        identity: IdentityStatus,
        verified_ids: Sequence[IdKey],
        *,
        unresolved_match: bool,
        legal_name: str,
        source_id: str,
        observed_at: datetime,
        evidence_id: str | None = None,
    ) -> MintPlan | MintBlocked:
        # Plan on the writer queue so concurrent runs cannot both mint the same identifier.
        def write(conn: Connection) -> MintPlan | MintBlocked:
            plan = plan_mint(
                identity,
                verified_ids,
                unresolved_match=unresolved_match,
                lookup=lambda key: self._companies.by_identifier(*key),
                resolve_id=self._companies.resolve_id,
                exists=self._reserved,
            )
            if isinstance(plan, MintBlocked):
                return plan
            if plan.create:
                CompanyWriter.mint_op(
                    company_id=plan.company_id,
                    legal_name=legal_name,
                    created_at=observed_at,
                    identity_status=identity.value,
                )(conn)
            for scheme, jurisdiction, value in plan.add_identifiers:
                CompanyWriter.add_identifier_op(
                    company_id=plan.company_id,
                    scheme=scheme,
                    jurisdiction=jurisdiction,
                    value=value,
                    source_id=source_id,
                    observed_at=observed_at,
                    evidence_id=evidence_id,
                )(conn)
            return plan

        return await self._store.write(write)
