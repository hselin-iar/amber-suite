"""Score entity pairs and apply the explicit identity decision table."""

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from amber.specialists.vendor_discovery.models import EntityFeatures


@dataclass(frozen=True)
class PairScore:
    name_score: Decimal
    shared_fields: frozenset[str] = frozenset()
    shared_identifier: bool = False
    contradicting_identifier: bool = False
    splink_probability: Decimal | None = None


@dataclass(frozen=True)
class ResolutionParams:
    t_match: Decimal
    t_near: Decimal
    splink_low: Decimal
    splink_high: Decimal


def corroboration(score: PairScore) -> frozenset[str]:
    return score.shared_fields & {"postal_code", "street", "domain", "phone"}


def decide_pair(
    score: PairScore, params: ResolutionParams
) -> Literal["same", "conflict", "possible", "different"]:
    if score.contradicting_identifier:
        return "conflict"
    if score.shared_identifier or (score.name_score >= params.t_match and corroboration(score)):
        return "same"
    probability = score.splink_probability
    if score.name_score >= params.t_near or (
        probability is not None and params.splink_low <= probability < params.splink_high
    ):
        return "possible"
    return "different"


def score_pair(
    a: EntityFeatures,
    b: EntityFeatures,
    splink_p: Decimal | None,
    *,
    name_match: Callable[[str, str], Decimal],
) -> PairScore:
    fields = ("postal_code", "street", "domain", "phone")
    shared = frozenset(
        field for field in fields if (value := getattr(a, field)) and value == getattr(b, field)
    )
    a_identifiers = {
        (scheme, jurisdiction): number for scheme, jurisdiction, number in a.identifiers
    }
    contradictions = any(
        (number_a := a_identifiers.get((scheme, jurisdiction))) is not None and number_a != number
        for scheme, jurisdiction, number in b.identifiers
    )
    return PairScore(
        name_score=name_match(a.normalized_name, b.normalized_name),
        shared_fields=shared,
        shared_identifier=bool(a.identifiers & b.identifiers),
        contradicting_identifier=contradictions,
        splink_probability=splink_p,
    )
