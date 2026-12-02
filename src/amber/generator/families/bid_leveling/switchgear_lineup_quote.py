"""Bid leveling family F2: medium-voltage switchgear lineup quotes (incl. adversarial)."""

from __future__ import annotations

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.bid_leveling._common import (
    BlFamilyParams,
    ScenarioKind,
    build_bl_case,
)

__all__ = ["FAMILY", "SwitchgearLineupQuoteFamily", "SwitchgearLineupQuoteParams"]

_SCENARIOS: tuple[ScenarioKind, ...] = (
    "clean",
    "entity_unresolved",
    "validity_expiring",
    "abnormally_low",
    "injection_bidder",
)


class SwitchgearLineupQuoteParams(BlFamilyParams):
    clean_rate_pct: int = 35


class SwitchgearLineupQuoteFamily:
    name: str = "bid_leveling.switchgear_lineup_quote"
    version: str = "1"
    specialist: SpecialistId = "bid_leveling"
    params_model: type[FamilyParams] = SwitchgearLineupQuoteParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = SwitchgearLineupQuoteParams.model_validate(params.model_dump())
        return build_bl_case(
            self,
            seed=seed,
            params=p,
            equipment_kind="switchgear",
            allowed_scenarios=_SCENARIOS,
            default_renderer="typst",
        )


FAMILY = SwitchgearLineupQuoteFamily()
register_family(FAMILY)
