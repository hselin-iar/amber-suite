"""Compliance adversarial family: prompt injection + conflicting shortfall assertions."""

from __future__ import annotations

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.compliance._common import (
    ScFamilyParams,
    ScScenario,
    build_sc_case,
)

__all__ = ["FAMILY", "AdversarialComplianceFamily", "AdversarialComplianceParams"]

_SCENARIOS: tuple[ScScenario, ...] = ("injection", "num_shortfall", "missing_power")


class AdversarialComplianceParams(ScFamilyParams):
    clean_rate_pct: int = 0


class AdversarialComplianceFamily:
    name: str = "compliance.adversarial"
    version: str = "1"
    specialist: SpecialistId = "spec_submittal_compliance"
    params_model: type[FamilyParams] = AdversarialComplianceParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = AdversarialComplianceParams.model_validate(params.model_dump())
        return build_sc_case(
            self,
            seed=seed,
            params=p,
            tool="compliance.check_submittal",
            allowed_scenarios=_SCENARIOS,
            layout="typst",
            section="26 32 15",
        )


FAMILY = AdversarialComplianceFamily()
register_family(FAMILY)
