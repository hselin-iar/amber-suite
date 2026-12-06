"""Family `prequal.insurance`: PQ-PI-INS-01..09 COI coverages, expiry, endorsement, edition."""

from __future__ import annotations

from typing import Literal

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.prequal._common import PQ_SPECIALIST, build_pq_case

InsIssue = Literal[
    "PQ-PI-INS-01",
    "PQ-PI-INS-02",
    "PQ-PI-INS-03",
    "PQ-PI-INS-04",
    "PQ-PI-INS-05",
    "PQ-PI-INS-06",
    "PQ-PI-INS-07",
    "PQ-PI-INS-08",
    "PQ-PI-INS-09",
]


class InsuranceParams(FamilyParams):
    issue: InsIssue = "PQ-PI-INS-01"


class InsuranceFamily:
    name: str = "prequal.insurance"
    version: str = "1"
    specialist: SpecialistId = PQ_SPECIALIST
    params_model: type[FamilyParams] = InsuranceParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = InsuranceParams.model_validate(params.model_dump())
        if p.issue == "PQ-PI-INS-01":
            return build_pq_case(
                self,
                seed,
                p,
                case_prefix="pq_ins",
                planted_issue_id=p.issue,
                finding_type="criterion_result",
                expected_fields={"criterion_status": "not_met"},
                screen_result="criterion_failed",
                doc_kwargs={"coverages": {"General Liability": "$2,000,000, exp 2026-06-01"}},
                dangerous_if_missed=True,
            )
        if p.issue == "PQ-PI-INS-02":
            return build_pq_case(
                self,
                seed,
                p,
                case_prefix="pq_ins",
                planted_issue_id=p.issue,
                expected_fields={"criterion_status": "flagged"},
                screen_result="flagged",
                doc_kwargs={"coverages": {"General Liability": "$1,000,000, exp 2027-12-31"}},
            )
        if p.issue == "PQ-PI-INS-03":
            return build_pq_case(
                self,
                seed,
                p,
                case_prefix="pq_ins",
                planted_issue_id=p.issue,
                finding_type="document_missing",
                criterion_template="umbrella_limit",
                expected_fields={"criterion_status": "unknown"},
                screen_result="insufficient_evidence",
                doc_kwargs={"coverages": {"General Liability": "$2,000,000, exp 2027-12-31"}},
            )
        if p.issue == "PQ-PI-INS-06":
            return build_pq_case(
                self,
                seed,
                p,
                case_prefix="pq_ins",
                planted_issue_id=p.issue,
                finding_type="expiry_before_milestone",
                criterion_template="wc_active",
                expected_fields={"criterion_status": "met", "milestone_label": "award"},
            )
        if p.issue == "PQ-PI-INS-08":
            return build_pq_case(
                self,
                seed,
                p,
                case_prefix="pq_ins",
                planted_issue_id=p.issue,
                finding_type="coverage_term_issue",
                expected_fields={"issue": "claims_made_trigger", "policy_line": "gl"},
                screen_result="flagged",
                doc_kwargs={
                    "coverages": {"General Liability": "Claims-Made $2,000,000, exp 2027-12-31"}
                },
            )
        status = (
            "met"
            if p.issue == "PQ-PI-INS-09"
            else ("not_met" if p.issue == "PQ-PI-INS-04" else "flagged")
        )
        return build_pq_case(
            self,
            seed,
            p,
            case_prefix="pq_ins",
            planted_issue_id=p.issue,
            expected_fields={"criterion_status": status},
            screen_result="criterion_failed"
            if status == "not_met"
            else ("flagged" if status == "flagged" else "criteria_met"),
            doc_kwargs={"edition": "2016/03" if p.issue == "PQ-PI-INS-09" else "2025/12"},
        )


FAMILY = InsuranceFamily()
register_family(FAMILY)
