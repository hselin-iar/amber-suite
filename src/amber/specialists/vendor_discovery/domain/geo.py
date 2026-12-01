"""Distance and radius calculations over supplied coordinates."""

from bisect import bisect_left
from collections.abc import Sequence
from decimal import Decimal
from math import asin, cos, radians, sin, sqrt

from amber.core.contract.tasks.vendor_discovery import GeoPoint

_EARTH_KM = 6371.0088


def haversine_km(a: GeoPoint, b: GeoPoint) -> Decimal:
    lat_a, lat_b = radians(a.lat_deg), radians(b.lat_deg)
    lat_delta = lat_b - lat_a
    lon_delta = radians(b.lon_deg - a.lon_deg)
    arc = sin(lat_delta / 2) ** 2 + cos(lat_a) * cos(lat_b) * sin(lon_delta / 2) ** 2
    return Decimal(str(2 * _EARTH_KM * asin(sqrt(min(1.0, arc))))).quantize(Decimal("0.1"))


def local_offsets_km(anchor: GeoPoint, point: GeoPoint) -> tuple[Decimal, Decimal]:
    lon_delta = (point.lon_deg - anchor.lon_deg + 540) % 360 - 180
    east = _EARTH_KM * radians(lon_delta) * cos(radians((point.lat_deg + anchor.lat_deg) / 2))
    north = _EARTH_KM * radians(point.lat_deg - anchor.lat_deg)
    return Decimal(str(east)).quantize(Decimal("0.1")), Decimal(str(north)).quantize(Decimal("0.1"))


def distance_band(km: Decimal, bands: Sequence[int]) -> int:
    return bisect_left(bands, km)


def border_flag(km: Decimal, radius_km: Decimal, precision_km: Decimal) -> bool:
    return abs(km - radius_km) <= precision_km
