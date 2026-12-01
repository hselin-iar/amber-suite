"""Resolve an anchor from offline postal or jurisdiction centroids."""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal

from amber.core.contract import Region
from amber.core.contract.tasks.vendor_discovery import AnchorPrecision, GeoPoint

from .geo import haversine_km


@dataclass(frozen=True)
class GeoAnchor:
    point: GeoPoint
    precision: AnchorPrecision
    precision_km: Decimal


@dataclass(frozen=True)
class GeocodeFailure:
    reason: str


@dataclass(frozen=True)
class GazetteerIndex:
    postal: Mapping[tuple[str, str], GeoAnchor]
    regions: Mapping[str, GeoAnchor]


def geocode(
    region: Region, anchor_point: GeoPoint | None, index: GazetteerIndex
) -> GeoAnchor | GeocodeFailure:
    if anchor_point is not None:
        return GeoAnchor(anchor_point, "POINT", Decimal(0))
    if region.postal_code is not None:
        return index.postal.get((region.country, region.postal_code)) or GeocodeFailure(
            "Unknown postal code"
        )
    return index.regions.get(region.iso_3166_2 or "") or GeocodeFailure("Unknown jurisdiction")


def states_in_radius(
    anchor: GeoAnchor, radius_km: Decimal, index: GazetteerIndex
) -> tuple[str, ...]:
    return tuple(
        sorted(
            code
            for code, region in index.regions.items()
            if haversine_km(anchor.point, region.point) <= radius_km + anchor.precision_km
        )
    )
