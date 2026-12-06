"""Family `lead_time.f2_clock_bounds`: LT-PI-CLOCK-START / LT-PI-CLOCK-END-INCOTERM."""

from __future__ import annotations

from typing import Literal

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.lead_time._common import LEAD_SPECIALIST, build_lt_case

ClockIssue = Literal["LT-PI-CLOCK-START", "LT-PI-CLOCK-END-INCOTERM"]


class F2ClockBoundsParams(FamilyParams):
    issue: ClockIssue = "LT-PI-CLOCK-START"


class F2ClockBoundsFamily:
    name: str = "lead_time.f2_clock_bounds"
    version: str = "1"
    specialist: SpecialistId = LEAD_SPECIALIST
    params_model: type[FamilyParams] = F2ClockBoundsParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = F2ClockBoundsParams.model_validate(params.model_dump())
        phrase = (
            "18 weeks after approved drawings (ex-works factory)"
            if p.issue == "LT-PI-CLOCK-START"
            else "18 weeks ARO CIF site unload"
        )
        return build_lt_case(
            self,
            seed,
            p,
            case_prefix="lt_f2",
            planted_issue_id=p.issue,
            lead_phrase=phrase,
        )


FAMILY = F2ClockBoundsFamily()
register_family(FAMILY)
