"""Bid leveling family F5: CSV spreadsheet bid schedule of values."""

from __future__ import annotations

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.bid_leveling._common import (
    BlFamilyParams,
    ScenarioKind,
    build_bl_case,
)

__all__ = ["FAMILY", "SpreadsheetBidFormFamily", "SpreadsheetBidFormParams"]

_SCENARIOS: tuple[ScenarioKind, ...] = (
    "clean",
    "arith_conflict",
    "abnormally_low",
    "clock_drawings",
)


class SpreadsheetBidFormParams(BlFamilyParams):
    clean_rate_pct: int = 35


class SpreadsheetBidFormFamily:
    name: str = "bid_leveling.spreadsheet_bid_form"
    version: str = "1"
    specialist: SpecialistId = "bid_leveling"
    params_model: type[FamilyParams] = SpreadsheetBidFormParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = SpreadsheetBidFormParams.model_validate(params.model_dump())
        return build_bl_case(
            self,
            seed=seed,
            params=p,
            equipment_kind="switchgear",
            allowed_scenarios=_SCENARIOS,
            default_renderer="csv",
        )


FAMILY = SpreadsheetBidFormFamily()
register_family(FAMILY)
