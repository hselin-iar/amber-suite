"""Family `prequal.registry`: PQ-PI-REG-01..04 SAM exclusion, possible match, absent."""

from __future__ import annotations

from typing import Literal

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.prequal._common import PQ_SPECIALIST, build_pq_case

RegIssue = Literal["PQ-PI-REG-01", "PQ-PI-REG-02", "PQ-PI-REG-03", "PQ-PI-REG-04"]


class RegistryParams(FamilyParams):
    issue: RegIssue = "PQ-PI-REG-01"


class RegistryFamily:
    name: str = "prequal.registry"
    version: str = "1"
    specialist: SpecialistId = PQ_SPECIALIST
    params_model: type[FamilyParams] = RegistryParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = RegistryParams.model_validate(params.model_dump())
        if p.issue == "PQ-PI-REG-01":
            return build_pq_case(
                self,
                seed,
                p,
                case_prefix="pq_reg",
                planted_issue_id=p.issue,
                finding_type="registry_exclusion_hit",
                criterion_template="exclusion_screen",
                expected_fields={"criterion_status": "not_met"},
                screen_result="criterion_failed",
                sam_status="excluded_uei",
                dangerous_if_missed=True,
            )
        if p.issue == "PQ-PI-REG-02":
            return build_pq_case(
                self,
                seed,
                p,
                case_prefix="pq_reg",
                planted_issue_id=p.issue,
                finding_type="registry_possible_match",
                criterion_template="exclusion_screen",
                expected_fields={"name_similarity": "0.85"},
                screen_result="flagged",
                sam_status="possible_match",
            )
        if p.issue == "PQ-PI-REG-03":
            return build_pq_case(
                self,
                seed,
                p,
                case_prefix="pq_reg",
                planted_issue_id=p.issue,
                finding_type="adverse_item",
                criterion_template="exclusion_screen",
                expected_fields={"possible": True},
                screen_result="flagged",
                sam_status="osha_willful_other_state",
            )
        return build_pq_case(
            self,
            seed,
            p,
            case_prefix="pq_reg",
            planted_issue_id=p.issue,
            finding_type="registry_not_found",
            criterion_template="exclusion_screen",
            expected_fields={"criterion_status": "unknown"},
            screen_result="insufficient_evidence",
            sam_status="absent",
        )


FAMILY = RegistryFamily()
register_family(FAMILY)
