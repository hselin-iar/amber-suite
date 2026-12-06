"""Family `lead_time.f6_optimistic_quote`: LT-PI-OPTIMISTIC quote vs market history."""

from __future__ import annotations

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.lead_time._common import LEAD_SPECIALIST, build_lt_case


class F6OptimisticQuoteParams(FamilyParams):
    pass


class F6OptimisticQuoteFamily:
    name: str = "lead_time.f6_optimistic_quote"
    version: str = "1"
    specialist: SpecialistId = LEAD_SPECIALIST
    params_model: type[FamilyParams] = F6OptimisticQuoteParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = F6OptimisticQuoteParams.model_validate(params.model_dump())
        return build_lt_case(
            self,
            seed,
            p,
            case_prefix="lt_f6",
            planted_issue_id="LT-PI-OPTIMISTIC",
            lead_phrase="6 weeks ARO",
        )


FAMILY = F6OptimisticQuoteFamily()
register_family(FAMILY)
