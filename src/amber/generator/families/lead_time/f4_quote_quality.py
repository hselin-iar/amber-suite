"""Family `lead_time.f4_quote_quality`: incomplete or expired vendor quotes."""

from __future__ import annotations

from typing import Literal

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.lead_time._common import LEAD_SPECIALIST, build_lt_case

QuoteIssue = Literal["LT-PI-QUOTE-INCOMPLETE", "LT-PI-QUOTE-EXPIRED"]


class F4QuoteQualityParams(FamilyParams):
    issue: QuoteIssue = "LT-PI-QUOTE-INCOMPLETE"


class F4QuoteQualityFamily:
    name: str = "lead_time.f4_quote_quality"
    version: str = "1"
    specialist: SpecialistId = LEAD_SPECIALIST
    params_model: type[FamilyParams] = F4QuoteQualityParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = F4QuoteQualityParams.model_validate(params.model_dump())
        if p.issue == "LT-PI-QUOTE-INCOMPLETE":
            return build_lt_case(
                self,
                seed,
                p,
                case_prefix="lt_f4",
                planted_issue_id=p.issue,
                lead_phrase="16 weeks (starting event omitted)",
            )
        return build_lt_case(
            self,
            seed,
            p,
            case_prefix="lt_f4",
            planted_issue_id=p.issue,
            quote_date="2025-11-01",
            valid_until="2026-01-31",
        )


FAMILY = F4QuoteQualityFamily()
register_family(FAMILY)
