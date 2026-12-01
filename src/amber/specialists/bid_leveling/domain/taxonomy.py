"""Taxonomy lookup helpers and unclassified fallback polarity routing (BL-20)."""

from __future__ import annotations

from amber.core.contract.tasks.bid_leveling import (
    CODE_TO_FINDING_TYPE,
    BlFindingType,
    Polarity,
    TaxonomyCode,
)

__all__ = ["classify_polarity_fallback", "finding_type_for_code"]


def finding_type_for_code(code: TaxonomyCode) -> BlFindingType:
    """Return output Finding type associated with a canonical 26-code TaxonomyCode."""
    return CODE_TO_FINDING_TYPE[code]


def classify_polarity_fallback(polarity: Polarity) -> BlFindingType:
    """Fallback Finding type for unclassified clauses (`taxonomy_code=None`) per §P.2.1."""
    if polarity in ("excluded", "by_others", "at_additional_cost"):
        return "exclusion"
    if polarity == "conditional":
        return "condition"
    return "qualification"
