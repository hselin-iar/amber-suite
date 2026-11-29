"""Rank candidates on the documented evidence features only."""

from collections import Counter
from collections.abc import Mapping
from typing import Literal

from amber.core.contract.tasks.vendor_discovery import (
    Completeness,
    EntityStatus,
    VendorCandidatePayload,
)

from .geo import distance_band

type SortKey = tuple[int, int, int, int, str]


def evidence_completeness(identity: bool, role: bool, fit: bool, location: bool) -> Completeness:
    entries: tuple[tuple[Literal["identity", "role", "fit", "location"], bool], ...] = (
        ("identity", identity),
        ("role", role),
        ("fit", fit),
        ("location", location),
    )
    features: list[Literal["identity", "role", "fit", "location"]] = [
        name for name, evidenced in entries if evidenced
    ]
    return Completeness(evidenced=len(features), features=features)


def is_eligible(
    candidate: VendorCandidatePayload, *, role_matches: bool, in_scope: bool, min_features: int
) -> bool:
    return (
        candidate.entity_status != EntityStatus.INACTIVE_PER_REGISTRY
        and role_matches
        and in_scope
        and candidate.evidence_completeness.evidenced >= min_features
    )


def sort_key(candidate: VendorCandidatePayload, *, role_tier: int, bands_km: list[int]) -> SortKey:
    return (
        role_tier,
        -candidate.evidence_completeness.evidenced,
        distance_band(candidate.distance_km, bands_km) if candidate.distance_km is not None else 0,
        candidate.source_age_days,
        candidate.company_id,
    )


def tie_groups(keys: Mapping[str, SortKey]) -> dict[str, str | None]:
    counts = Counter(key[:4] for key in keys.values())
    groups = {
        key: f"TG-{number}"
        for number, key in enumerate(sorted(key for key, count in counts.items() if count > 1), 1)
    }
    return {company_id: groups.get(key[:4]) for company_id, key in keys.items()}
