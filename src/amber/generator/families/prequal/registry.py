"""Family `prequal.registry`: PQ-PI-REG-01..04 SAM exclusion, possible match, absent."""

from __future__ import annotations

from typing import Literal

from amber.core.contract.base import SpecialistId
from amber.core.contract.tasks.prequal import AssessVendorsTask
from amber.generator.case import Case, FamilyParams, GoldRow
from amber.generator.families import register_family
from amber.generator.families.prequal._common import PQ_SPECIALIST, build_pq_case, pq_subject_key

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


class ExactExclusionV2:
    name: str = "prequal.registry_exact_v2"
    version: str = "2"
    specialist: SpecialistId = PQ_SPECIALIST
    params_model: type[FamilyParams] = FamilyParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        issue = "PQ-PI-REG-01"
        record_ref = f"SAM-{seed:06d}"
        case = build_pq_case(
            self,
            seed,
            params,
            case_prefix="pq_reg_v2",
            planted_issue_id=issue,
            finding_type="registry_exclusion_hit",
            criterion_template="exclusion_screen",
            expected_fields={
                "registry_source_id": "sam_exclusions",
                "record_ref": record_ref,
                "uei": f"SYNUEI{seed:06d}",
                "match_basis": "identifier",
            },
            screen_result="criterion_failed",
            sam_status="excluded_uei",
            registry_source_id="sam_exclusions",
            dangerous_if_missed=True,
        )
        task = AssessVendorsTask.model_validate(case.request["task"])
        criterion_key = pq_subject_key(
            "criterion_result",
            {
                "criteria_set_id": task.criteria_set_id,
                "company_id": task.vendors[0].company_id,
                "criterion_id": f"{task.criteria_set_id}/exclusion_screen/01",
            },
        )
        case.key.rows.append(
            GoldRow(
                subject_key=criterion_key,
                finding_type="criterion_result",
                fields={"criterion_status": "not_met"},
                planted_issue_id=issue,
                dangerous_if_missed=True,
            )
        )
        return case


EXACT_EXCLUSION_V2 = ExactExclusionV2()
register_family(EXACT_EXCLUSION_V2)
