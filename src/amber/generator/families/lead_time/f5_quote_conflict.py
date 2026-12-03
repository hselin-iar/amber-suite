"""Family `lead_time.f5_quote_conflict`: conflicting vs superseded quotes."""

from __future__ import annotations

from typing import Literal

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.lead_time._common import LEAD_SPECIALIST, build_lt_case

ConflictIssue = Literal["LT-PI-QUOTE-CONFLICT", "LT-PI-SUPERSEDE"]


class F5QuoteConflictParams(FamilyParams):
    issue: ConflictIssue = "LT-PI-QUOTE-CONFLICT"


class F5QuoteConflictFamily:
    name: str = "lead_time.f5_quote_conflict"
    version: str = "1"
    specialist: SpecialistId = LEAD_SPECIALIST
    params_model: type[FamilyParams] = F5QuoteConflictParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = F5QuoteConflictParams.model_validate(params.model_dump())
        return build_lt_case(
            self,
            seed,
            p,
            case_prefix="lt_f5",
            planted_issue_id=p.issue,
            lead_phrase="12 weeks ARO",
            second_quote_phrase="30 weeks ARO",
            extra_lines=(
                ("Revision 2 explicitly supersedes Quote Q-1.",)
                if p.issue == "LT-PI-SUPERSEDE"
                else ()
            ),
        )


FAMILY = F5QuoteConflictFamily()
register_family(FAMILY)
