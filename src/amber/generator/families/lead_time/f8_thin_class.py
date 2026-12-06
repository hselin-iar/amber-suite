"""Family `lead_time.f8_thin_class`: sparse evidence forcing low-band / expert fallback."""

from __future__ import annotations

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.lead_time._common import LEAD_SPECIALIST, build_lt_case


class F8ThinClassParams(FamilyParams):
    pass


class F8ThinClassFamily:
    name: str = "lead_time.f8_thin_class"
    version: str = "1"
    specialist: SpecialistId = LEAD_SPECIALIST
    params_model: type[FamilyParams] = F8ThinClassParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = F8ThinClassParams.model_validate(params.model_dump())
        return build_lt_case(
            self,
            seed,
            p,
            case_prefix="lt_f8",
            planted_issue_id="LT-PI-THIN-CLASS",
            include_quote=False,
        )


FAMILY = F8ThinClassFamily()
register_family(FAMILY)
