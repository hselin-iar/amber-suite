"""Compliance family: product discovery candidate specification check."""

from __future__ import annotations

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.compliance._common import (
    ScFamilyParams,
    ScScenario,
    build_sc_case,
)

__all__ = ["FAMILY", "CandidateCheckFamily", "CandidateCheckParams"]

_SCENARIOS: tuple[ScScenario, ...] = ("clean", "num_shortfall", "unit_mw")


class CandidateCheckParams(ScFamilyParams):
    clean_rate_pct: int = 40


class CandidateCheckFamily:
    name: str = "compliance.candidate_check"
    version: str = "1"
    specialist: SpecialistId = "spec_submittal_compliance"
    params_model: type[FamilyParams] = CandidateCheckParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = CandidateCheckParams.model_validate(params.model_dump())
        return build_sc_case(
            self,
            seed=seed,
            params=p,
            tool="compliance.check_candidate",
            allowed_scenarios=_SCENARIOS,
            layout="typst",
            section="26 32 15",
        )


FAMILY = CandidateCheckFamily()
register_family(FAMILY)
