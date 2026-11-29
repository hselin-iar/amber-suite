"""Plan company identity writes without combining existing companies."""

from base64 import b32encode
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from hashlib import sha256
from typing import Literal

from amber.core.contract.tasks.vendor_discovery import IdentityStatus

type IdKey = tuple[str, str, str]

_SCHEME_ORDER = {"SOS": 0, "LEI": 1, "UEI": 2, "LICENCE": 3}


@dataclass(frozen=True)
class MintPlan:
    company_id: str
    create: bool
    add_identifiers: tuple[IdKey, ...]
    collision_extended: bool = False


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
