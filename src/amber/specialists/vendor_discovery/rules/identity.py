"""Resolve the identity evidence class without minting a company."""

from amber.core.contract.tasks.vendor_discovery import (
    EntityStatus,
    GapItem,
    IdentityStatus,
    Role,
    RoleBasis,
)


def decide_identity(
    *,
    registry_matches: int,
    independent_sources: int,
    contradictory_identifiers: bool,
) -> IdentityStatus:
    if registry_matches > 1 or contradictory_identifiers:
        return IdentityStatus.CONFLICT
    if independent_sources >= 2:
        return IdentityStatus.MULTI_SOURCE_CONFIRMED
    return IdentityStatus.REGISTRY_MATCHED if registry_matches == 1 else IdentityStatus.UNVERIFIED


def apply_registry_status(
    status: str | None,
    *,
    active_terms: frozenset[str],
    inactive_terms: frozenset[str],
) -> EntityStatus:
    observed = (status or "").strip().casefold()
    if observed and observed in inactive_terms:
        return EntityStatus.INACTIVE_PER_REGISTRY
    if observed and observed in active_terms:
        return EntityStatus.ACTIVE_PER_REGISTRY
    return EntityStatus.STATUS_UNKNOWN


def apply_role_basis(role: Role, basis: RoleBasis, *, names_company: bool) -> Role:
    if role in (Role.AUTHORIZED_DISTRIBUTOR, Role.MANUFACTURER_REP) and (
        basis != RoleBasis.MAKER_CHANNEL or not names_company
    ):
        return Role.DISTRIBUTOR_UNVERIFIED
    return role


def forward_gaps(*, snapshot_only: bool) -> list[GapItem]:
    return [item for item in GapItem if snapshot_only or item != GapItem.LIVE_REGISTRY_CHECK]
