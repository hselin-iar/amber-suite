from decimal import Decimal

from amber.core.contract import Region
from amber.core.contract.tasks.vendor_discovery import GeoPoint, VendorCandidatePayload
from amber.specialists.vendor_discovery.domain.gazetteer import (
    GazetteerIndex,
    GeoAnchor,
    GeocodeFailure,
    geocode,
)
from amber.specialists.vendor_discovery.domain.ranking import (
    evidence_completeness,
    is_eligible,
    sort_key,
    tie_groups,
)


def test_geocode_uses_point_postal_and_jurisdiction() -> None:
    point = GeoPoint(lat_deg=Decimal(37), lon_deg=Decimal(-77))
    region = Region(country="US", iso_3166_2="US-VA")
    postal = GeoAnchor(point, "POSTAL", Decimal(2))
    jurisdiction = GeoAnchor(point, "REGION", Decimal(10))
    index = GazetteerIndex({("US", "23220"): postal}, {"US-VA": jurisdiction})
    assert geocode(region, point, index) == GeoAnchor(point, "POINT", Decimal(0))
    assert geocode(region, None, index) == jurisdiction
    assert geocode(Region(country="US", postal_code="23220"), None, index) == postal
    assert isinstance(
        geocode(Region(country="US", postal_code="00000"), None, index), GeocodeFailure
    )


def test_rank_ignores_delivery_evidence() -> None:
    candidate = VendorCandidatePayload.model_validate(
        {
            "company_id": "SYN-1",
            "legal_name": "Synthetic Company",
            "identity_status": "REGISTRY_MATCHED",
            "entity_status": "STATUS_UNKNOWN",
            "role": "INSTALLER",
            "role_basis": "REGISTRY_CLASS",
            "anchor_precision": "POSTAL",
            "distance_km": "50",
            "evidence_completeness": evidence_completeness(True, True, True, False),
            "source_age_days": 2,
            "rank": 1,
            "sort_key": [],
        }
    )
    assert is_eligible(candidate, role_matches=True, in_scope=True, min_features=2)
    bands = [50, 100, 200]
    key = sort_key(candidate, role_tier=1, bands_km=bands)
    assert key == sort_key(
        candidate.model_copy(update={"has_delivery_evidence": True}), role_tier=1, bands_km=bands
    )
    assert tie_groups({"SYN-1": key, "SYN-2": (*key[:4], "SYN-2")}) == {
        "SYN-1": "TG-1",
        "SYN-2": "TG-1",
    }
