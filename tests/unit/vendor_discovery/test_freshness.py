from datetime import date
from decimal import Decimal

import pytest

from amber.core.contract.tasks.vendor_discovery import (
    EntityStatus,
    GapItem,
    IdentityStatus,
    Role,
    RoleBasis,
)
from amber.specialists.vendor_discovery.domain.freshness import (
    is_stale,
    source_age_days,
    valid_until,
)
from amber.specialists.vendor_discovery.rules.identity import (
    apply_registry_status,
    apply_role_basis,
    decide_identity,
    forward_gaps,
)
from amber.specialists.vendor_discovery.rules.radius import apply_shortfall


def test_freshness_uses_the_injected_date() -> None:
    retrieved = date(2026, 1, 1)
    assert source_age_days(retrieved, date(2026, 1, 31)) == 30
    assert valid_until([(retrieved, 90), (retrieved, 30)]) == date(2026, 1, 31)
    assert not is_stale(360, 12)
    assert is_stale(361, 12)
    with pytest.raises(ValueError, match="newer"):
        source_age_days(retrieved, date(2025, 12, 31))


def test_independent_evidence_and_registry_status() -> None:
    assert (
        decide_identity(registry_matches=2, independent_sources=2, contradictory_identifiers=False)
        == IdentityStatus.CONFLICT
    )
    assert (
        decide_identity(registry_matches=0, independent_sources=1, contradictory_identifiers=False)
        == IdentityStatus.UNVERIFIED
    )
    assert (
        apply_registry_status(
            None, active_terms=frozenset({"active"}), inactive_terms=frozenset({"inactive"})
        )
        == EntityStatus.STATUS_UNKNOWN
    )
    assert (
        apply_role_basis(Role.AUTHORIZED_DISTRIBUTOR, RoleBasis.SELF_CLAIMED, names_company=True)
        == Role.DISTRIBUTOR_UNVERIFIED
    )
    assert GapItem.LIVE_REGISTRY_CHECK in forward_gaps(snapshot_only=True)
    assert GapItem.LIVE_REGISTRY_CHECK not in forward_gaps(snapshot_only=False)


def test_radius_shortfall_suggests_widening_without_including_outside_candidates() -> None:
    result = apply_shortfall(
        [Decimal(50), Decimal(125)], Decimal(100), minimum=2, suggested_step=Decimal("1.5")
    )
    assert result.inside_count == result.outside_count == 1
    assert result.suggested_radius_km == Decimal(150)
