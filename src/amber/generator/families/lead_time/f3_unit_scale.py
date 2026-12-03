"""Family `lead_time.f3_unit_scale`: day-type, months, and kW/kVA unit normalization traps."""

from __future__ import annotations

from typing import Literal

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.lead_time._common import LEAD_SPECIALIST, build_lt_case

UnitIssue = Literal["LT-PI-UNIT-DAYTYPE", "LT-PI-UNIT-MONTHS", "LT-PI-UNIT-KW-KVA"]


class F3UnitScaleParams(FamilyParams):
    issue: UnitIssue = "LT-PI-UNIT-DAYTYPE"


class F3UnitScaleFamily:
    name: str = "lead_time.f3_unit_scale"
    version: str = "1"
    specialist: SpecialistId = LEAD_SPECIALIST
    params_model: type[FamilyParams] = F3UnitScaleParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = F3UnitScaleParams.model_validate(params.model_dump())
        if p.issue == "LT-PI-UNIT-DAYTYPE":
            phrase = "90 working days ARO"
            lines: tuple[str, ...] = ()
        elif p.issue == "LT-PI-UNIT-MONTHS":
            phrase = "4 to 5 months ARO"
            lines = ()
        else:
            phrase = "20 weeks ARO for 500 kW unit"
            lines = ("Specification rating requires 500 kVA standby output (PF not stated).",)
        return build_lt_case(
            self,
            seed,
            p,
            case_prefix="lt_f3",
            planted_issue_id=p.issue,
            lead_phrase=phrase,
            extra_lines=lines,
        )


FAMILY = F3UnitScaleFamily()
register_family(FAMILY)
