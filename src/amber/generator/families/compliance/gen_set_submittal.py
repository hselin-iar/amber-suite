"""Compliance family: diesel generator submittal check (Typst PDF)."""

from __future__ import annotations

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.compliance._common import (
    ScFamilyParams,
    ScScenario,
    build_sc_case,
)

__all__ = ["FAMILY", "GenSetSubmittalFamily", "GenSetSubmittalParams"]

_SCENARIOS: tuple[ScScenario, ...] = (
    "clean",
    "num_shortfall",
    "unit_mw",
    "missing_power",
    "missing_submittal",
)


class GenSetSubmittalParams(ScFamilyParams):
    clean_rate_pct: int = 35


class GenSetSubmittalFamily:
    name: str = "compliance.gen_set_submittal"
    version: str = "1"
    specialist: SpecialistId = "spec_submittal_compliance"
    params_model: type[FamilyParams] = GenSetSubmittalParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = GenSetSubmittalParams.model_validate(params.model_dump())
        return build_sc_case(
            self,
            seed=seed,
            params=p,
            tool="compliance.check_submittal",
            allowed_scenarios=_SCENARIOS,
            layout="typst",
            section="26 32 15",
        )


FAMILY = GenSetSubmittalFamily()
register_family(FAMILY)
