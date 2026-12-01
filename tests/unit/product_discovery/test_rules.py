from decimal import Decimal

from amber.specialists.product_discovery.domain.cells import (
    CellResult,
    Offer,
    Requirement,
    compute_cell,
)
from amber.specialists.product_discovery.domain.completeness import compute
from amber.specialists.product_discovery.rules import cell_effects, clause_effects, restrict_listing


def test_failed_required_cells_are_evidenced_but_missing_must_match_restricts() -> None:
    requirement = Requirement("SYN-REQ", ">=", Decimal(10), "kW", "real_power", must_match=True)
    missing = CellResult("UNKNOWN", requirement.value)
    effects = cell_effects(requirement, missing)
    assert [effect.id for effect in effects] == ["A1-H4"]
    assert restrict_listing("SHORTLIST_FOR_REVIEW", effects) == "INSUFFICIENT_EVIDENCE"
    compared = compute_cell(
        requirement,
        [Offer(Decimal(8), "kW", "real_power", "DATASHEET", verified=True)],
        near_miss_pct=None,
    )
    result = compute("SYN-PRODUCT", [(requirement, compared)], minimum_pct=Decimal(80))
    assert result.required_evidenced == 1
    assert result.listed_as == "SHORTLIST_FOR_REVIEW"


def test_certification_cap_and_clause_block() -> None:
    requirement = Requirement(
        "SYN-CERT", "present", "SYN-STANDARD", None, None, kind="certification"
    )
    claim = Offer("SYN-STANDARD", None, None, "DATASHEET", verified=True)
    claimed_cell = compute_cell(requirement, [claim], near_miss_pct=None)
    assert claimed_cell.status == "CLAIMED_ONLY"
    assert cell_effects(requirement, claimed_cell)[0].id == "A1-H6"
    (effect,) = clause_effects("SOLE_SOURCE", "NOT_PERMITTED")
    assert effect.id == "A1-H1"
    assert effect.blocking
