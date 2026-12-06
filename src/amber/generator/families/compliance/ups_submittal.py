"""Compliance family: standby power / UPS tabular submittal check (ReportLab PDF)."""

from __future__ import annotations

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.compliance._common import (
    ScFamilyParams,
    ScScenario,
    build_sc_case,
)

__all__ = ["FAMILY", "UpsSubmittalFamily", "UpsSubmittalParams"]

_SCENARIOS: tuple[ScScenario, ...] = ("clean", "num_shortfall", "unit_mw", "missing_power")


class UpsSubmittalParams(ScFamilyParams):
    clean_rate_pct: int = 35


class UpsSubmittalFamily:
    name: str = "compliance.ups_submittal"
    version: str = "1"
    specialist: SpecialistId = "spec_submittal_compliance"
    params_model: type[FamilyParams] = UpsSubmittalParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = UpsSubmittalParams.model_validate(params.model_dump())
        return build_sc_case(
            self,
            seed=seed,
            params=p,
            tool="compliance.check_submittal",
            allowed_scenarios=_SCENARIOS,
            layout="reportlab",
            section="26 33 53",
        )


FAMILY = UpsSubmittalFamily()
register_family(FAMILY)
