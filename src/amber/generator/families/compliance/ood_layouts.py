"""Compliance OOD layout family: two-column ReportLab submittal tables."""

from __future__ import annotations

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.compliance._common import (
    ScFamilyParams,
    ScScenario,
    build_sc_case,
)

__all__ = ["FAMILY", "OodLayoutsComplianceFamily", "OodLayoutsComplianceParams"]

_SCENARIOS: tuple[ScScenario, ...] = ("clean", "unit_mw", "num_shortfall")


class OodLayoutsComplianceParams(ScFamilyParams):
    clean_rate_pct: int = 40


class OodLayoutsComplianceFamily:
    name: str = "compliance.ood_layouts"
    version: str = "1"
    specialist: SpecialistId = "spec_submittal_compliance"
    params_model: type[FamilyParams] = OodLayoutsComplianceParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = OodLayoutsComplianceParams.model_validate(params.model_dump())
        return build_sc_case(
            self,
            seed=seed,
            params=p,
            tool="compliance.check_submittal",
            allowed_scenarios=_SCENARIOS,
            layout="twocol",
            section="26 32 15",
        )


FAMILY = OodLayoutsComplianceFamily()
register_family(FAMILY)
