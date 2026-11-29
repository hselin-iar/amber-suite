"""Normalized facts used by the pure discovery checks."""

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class EntityFeatures:
    normalized_name: str
    identifiers: frozenset[tuple[str, str, str]] = frozenset()
    postal_code: str | None = None
    street: str | None = None
    domain: str | None = None
    phone: str | None = None


@dataclass(frozen=True)
class RadiusResult:
    inside_count: int
    outside_count: int
    suggested_radius_km: Decimal | None
