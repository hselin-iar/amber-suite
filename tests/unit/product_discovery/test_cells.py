from decimal import Decimal

from amber.core.contract.tasks.product_discovery import PdCondition
from amber.specialists.product_discovery.domain.cells import Offer, Requirement, compute_cell


def test_claim_only_can_never_meet_requirement() -> None:
    req = Requirement("SYN-REQ", ">=", Decimal(10), "kW", "real_power")
    offer = Offer(Decimal(12), "kW", "real_power", "CLAIM_ONLY", verified=True)
    result = compute_cell(req, [offer], near_miss_pct=None)
    assert result.status == "CLAIMED_ONLY"


def test_no_offer_and_wrong_kind_are_distinct() -> None:
    req = Requirement("SYN-REQ", ">=", Decimal(10), "kW", "real_power")
    offer = Offer(Decimal(12), "kV.A", "apparent_power", "DATASHEET", verified=True)
    assert compute_cell(req, [], near_miss_pct=None).status == "UNKNOWN"
    assert compute_cell(req, [offer], near_miss_pct=None).status == "CONFLICT_CONDITION"


def test_wrong_rating_class_and_strict_boundary() -> None:
    req = Requirement(
        "SYN-REQ",
        ">",
        Decimal(10),
        "kW",
        "real_power",
        condition=PdCondition(rating_class="ISO_PRP"),
    )
    assert (
        compute_cell(
            req,
            [
                Offer(
                    Decimal(10),
                    "kW",
                    "real_power",
                    "DATASHEET",
                    verified=True,
                    condition=PdCondition(rating_class="ISO_ESP"),
                ),
            ],
            near_miss_pct=None,
        ).status
        == "CONFLICT_CONDITION"
    )
    assert (
        compute_cell(
            req,
            [
                Offer(
                    Decimal(10),
                    "kW",
                    "real_power",
                    "DATASHEET",
                    verified=True,
                    condition=PdCondition(rating_class="ISO_PRP"),
                ),
            ],
            near_miss_pct=None,
        ).status
        == "NOT_MET"
    )
