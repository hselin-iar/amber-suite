from decimal import Decimal

from amber.core.contract.tasks.vendor_discovery import GeoPoint
from amber.specialists.vendor_discovery.domain.egress_text import scope_summary_ok
from amber.specialists.vendor_discovery.domain.geo import border_flag, distance_band, haversine_km
from amber.specialists.vendor_discovery.domain.lint import lint_neutral


def test_distance_and_radius_border() -> None:
    a, b = (
        GeoPoint(lat_deg=Decimal(0), lon_deg=Decimal(0)),
        GeoPoint(lat_deg=Decimal(0), lon_deg=Decimal(1)),
    )
    assert haversine_km(a, b) == Decimal("111.2")
    assert distance_band(Decimal(50), [50, 100, 200]) == 0
    assert border_flag(Decimal(102), Decimal(100), Decimal(2))


def test_scope_and_vocabulary() -> None:
    assert scope_summary_ok("Electrical work", frozenset(), frozenset())
    assert not scope_summary_ok("Value 500 dollars", frozenset(), frozenset())
    assert not scope_summary_ok("Project Falcon", frozenset({"falcon"}), frozenset())
    assert lint_neutral("The supplier is BEST.") == ["best"]
    assert lint_neutral("bestow") == []
