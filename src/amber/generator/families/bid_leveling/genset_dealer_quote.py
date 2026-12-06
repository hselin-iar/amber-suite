"""Bid leveling family F1: multi-bidder diesel generator dealer quote package."""

from __future__ import annotations

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.bid_leveling._common import (
    BlFamilyParams,
    ScenarioKind,
    build_bl_case,
)

__all__ = ["FAMILY", "GensetDealerQuoteFamily", "GensetDealerQuoteParams"]

_SCENARIOS: tuple[ScenarioKind, ...] = (
    "clean",
    "exclusion_crane",
    "arith_conflict",
    "escalation_ppi",
    "missing_addendum",
    "clock_drawings",
)


class GensetDealerQuoteParams(BlFamilyParams):
    clean_rate_pct: int = 35


class GensetDealerQuoteFamily:
    name: str = "bid_leveling.genset_dealer_quote"
    version: str = "1"
    specialist: SpecialistId = "bid_leveling"
    params_model: type[FamilyParams] = GensetDealerQuoteParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = GensetDealerQuoteParams.model_validate(params.model_dump())
        return build_bl_case(
            self,
            seed=seed,
            params=p,
            equipment_kind="genset",
            allowed_scenarios=_SCENARIOS,
            default_renderer="typst",
        )


FAMILY = GensetDealerQuoteFamily()
register_family(FAMILY)
