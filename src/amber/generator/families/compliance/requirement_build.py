"""Compliance family: specification and addendum requirement-set extraction."""

from __future__ import annotations

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.compliance._common import (
    ScFamilyParams,
    ScScenario,
    build_sc_case,
)

__all__ = ["FAMILY", "RequirementBuildFamily", "RequirementBuildParams"]

_SCENARIOS: tuple[ScScenario, ...] = ("clean", "addendum_increase")


class RequirementBuildParams(ScFamilyParams):
    clean_rate_pct: int = 50


class RequirementBuildFamily:
    name: str = "compliance.requirement_build"
    version: str = "1"
    specialist: SpecialistId = "spec_submittal_compliance"
    params_model: type[FamilyParams] = RequirementBuildParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = RequirementBuildParams.model_validate(params.model_dump())
        return build_sc_case(
            self,
            seed=seed,
            params=p,
            tool="compliance.build_requirement_set",
            allowed_scenarios=_SCENARIOS,
            layout="typst",
            section="26 32 15",
        )


FAMILY = RequirementBuildFamily()
register_family(FAMILY)
