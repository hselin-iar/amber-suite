from decimal import Decimal

from amber.specialists.vendor_discovery.domain.legal_form import split_name
from amber.specialists.vendor_discovery.domain.pairs import PairScore, ResolutionParams, decide_pair
from amber.specialists.vendor_discovery.domain.privacy import possible_private_individual


def test_legal_form_and_alias() -> None:
    parts = split_name("The Synthetic LLC d/b/a Synthetic Trades", {"llc": "LLC"}, version="test")
    assert (parts.core, parts.legal_form, parts.aliases) == (
        "synthetic",
        "LLC",
        ("synthetic trades",),
    )


def test_pair_decision_needs_corroboration_and_never_overrides_conflict() -> None:
    params = ResolutionParams(Decimal(".92"), Decimal(".80"), Decimal(".5"), Decimal(".9"))
    assert decide_pair(PairScore(Decimal(1)), params) == "possible"
    assert decide_pair(PairScore(Decimal(1), frozenset({"postal_code"})), params) == "same"
    assert (
        decide_pair(
            PairScore(Decimal(1), shared_identifier=True, contradicting_identifier=True), params
        )
        == "conflict"
    )
    assert decide_pair(PairScore(Decimal(".3")), params) == "different"


def test_private_signals() -> None:
    assert (
        possible_private_individual(
            entity_type="SOLE TRADER",
            text="",
            entity_types=["sole trader"],
            residential_phrases=[],
            sole_trader_phrases=[],
        )
        == "registry_entity_type"
    )
