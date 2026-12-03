"""Family `lead_time.f1_clean_quote`: clean quote + market evidence."""

from __future__ import annotations

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.lead_time._common import LEAD_SPECIALIST, build_lt_case


class F1CleanQuoteParams(FamilyParams):
    pass


class F1CleanQuoteFamily:
    name: str = "lead_time.f1_clean_quote"
    version: str = "1"
    specialist: SpecialistId = LEAD_SPECIALIST
    params_model: type[FamilyParams] = F1CleanQuoteParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = F1CleanQuoteParams.model_validate(params.model_dump())
        return build_lt_case(
            self,
            seed,
            p,
            case_prefix="lt_f1",
            planted_issue_id=None,
        )


FAMILY = F1CleanQuoteFamily()
register_family(FAMILY)
