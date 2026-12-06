"""Bid leveling family F6: mixed bidder commercial package across layouts."""

from __future__ import annotations

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.bid_leveling._common import (
    BlFamilyParams,
    ScenarioKind,
    build_bl_case,
)

__all__ = ["FAMILY", "MixedPackageFamily", "MixedPackageParams"]

_SCENARIOS: tuple[ScenarioKind, ...] = (
    "clean",
    "exclusion_crane",
    "escalation_ppi",
    "entity_unresolved",
    "validity_expiring",
)


class MixedPackageParams(BlFamilyParams):
    clean_rate_pct: int = 40


class MixedPackageFamily:
    name: str = "bid_leveling.mixed_package"
    version: str = "1"
    specialist: SpecialistId = "bid_leveling"
    params_model: type[FamilyParams] = MixedPackageParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = MixedPackageParams.model_validate(params.model_dump())
        return build_bl_case(
            self,
            seed=seed,
            params=p,
            equipment_kind="mdb" if seed % 2 else "genset",
            allowed_scenarios=_SCENARIOS,
            default_renderer="typst",
        )


FAMILY = MixedPackageFamily()
register_family(FAMILY)
