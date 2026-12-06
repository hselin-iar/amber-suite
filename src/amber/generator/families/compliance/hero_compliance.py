"""Compliance hero-package family (SYN-DC1-GEN standby power scenarios)."""

from __future__ import annotations

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.compliance._common import (
    ScFamilyParams,
    ScScenario,
    build_sc_case,
)

__all__ = ["FAMILY", "HeroComplianceFamily", "HeroComplianceParams"]

_SCENARIOS: tuple[ScScenario, ...] = ("clean", "unit_mw", "num_shortfall", "missing_power")


class HeroComplianceParams(ScFamilyParams):
    clean_rate_pct: int = 35


class HeroComplianceFamily:
    name: str = "compliance.hero_compliance"
    version: str = "1"
    specialist: SpecialistId = "spec_submittal_compliance"
    params_model: type[FamilyParams] = HeroComplianceParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = HeroComplianceParams.model_validate(params.model_dump())
        return build_sc_case(
            self,
            seed=seed,
            params=p,
            tool="compliance.check_submittal",
            allowed_scenarios=_SCENARIOS,
            layout="typst",
            section="26 32 15",
        )


FAMILY = HeroComplianceFamily()
register_family(FAMILY)
