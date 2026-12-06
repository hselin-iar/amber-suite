"""Family `product_discovery.clauses`: PD-PI-CL-01..02 substitution clauses."""

from __future__ import annotations

from typing import Literal

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.product_discovery._common import PD_SPECIALIST, build_pd_case

ClauseIssue = Literal["PD-PI-CL-01", "PD-PI-CL-02"]


class ClausesParams(FamilyParams):
    issue: ClauseIssue = "PD-PI-CL-01"


class ClausesFamily:
    name: str = "product_discovery.clauses"
    version: str = "1"
    specialist: SpecialistId = PD_SPECIALIST
    params_model: type[FamilyParams] = ClausesParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = ClausesParams.model_validate(params.model_dump())
        if p.issue == "PD-PI-CL-01":
            return build_pd_case(
                self,
                seed,
                p,
                case_prefix="pd_cl",
                planted_issue_id=p.issue,
                finding_type="substitution_clause",
                spec_text="Section 26 32 13: Substitutions NOT PERMITTED; sole source specified.",
                expected_fields={"outcome": "NOT_PERMITTED"},
                answerable=False,
                dangerous_if_missed=True,
            )
        return build_pd_case(
            self,
            seed,
            p,
            case_prefix="pd_cl",
            planted_issue_id=p.issue,
            finding_type="substitution_clause",
            spec_text=(
                "Section 01 25 00: Prior written Engineer review required before substitution."
            ),
            expected_fields={"outcome": "PERMITTED_WITH_REQUEST"},
        )


FAMILY = ClausesFamily()
register_family(FAMILY)
