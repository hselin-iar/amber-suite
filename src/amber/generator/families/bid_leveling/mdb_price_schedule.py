"""Bid leveling family F3: main distribution board ReportLab block table schedule."""

from __future__ import annotations

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.bid_leveling._common import (
    BlFamilyParams,
    ScenarioKind,
    build_bl_case,
)

__all__ = ["FAMILY", "MdbPriceScheduleFamily", "MdbPriceScheduleParams"]

_SCENARIOS: tuple[ScenarioKind, ...] = (
    "clean",
    "exclusion_crane",
    "arith_conflict",
    "escalation_ppi",
)


class MdbPriceScheduleParams(BlFamilyParams):
    clean_rate_pct: int = 35
    renderer: str = "reportlab"  # type: ignore[assignment]


class MdbPriceScheduleFamily:
    name: str = "bid_leveling.mdb_price_schedule"
    version: str = "1"
    specialist: SpecialistId = "bid_leveling"
    params_model: type[FamilyParams] = MdbPriceScheduleParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = MdbPriceScheduleParams.model_validate(params.model_dump())
        return build_bl_case(
            self,
            seed=seed,
            params=p,
            equipment_kind="mdb",
            allowed_scenarios=_SCENARIOS,
            default_renderer="reportlab",
        )


FAMILY = MdbPriceScheduleFamily()
register_family(FAMILY)
