"""Detect a radius shortfall without widening the request."""

from collections.abc import Iterable
from decimal import Decimal

from amber.specialists.vendor_discovery.models import RadiusResult


def apply_shortfall(
    distances: Iterable[Decimal],
    radius_km: Decimal,
    *,
    minimum: int,
    suggested_step: Decimal,
) -> RadiusResult:
    inside = outside = 0
    for distance in distances:
        if distance <= radius_km:
            inside += 1
        else:
            outside += 1
    return RadiusResult(
        inside_count=inside,
        outside_count=outside,
        suggested_radius_km=radius_km * suggested_step if inside < minimum else None,
    )
