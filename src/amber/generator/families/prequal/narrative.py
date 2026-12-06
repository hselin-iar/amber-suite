"""Family `prequal.narrative`: PQ-PI-NAR-01..03 questionnaire litigation, marketing, exp."""

from __future__ import annotations

from typing import Literal

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.prequal._common import PQ_SPECIALIST, build_pq_case

NarIssue = Literal["PQ-PI-NAR-01", "PQ-PI-NAR-02", "PQ-PI-NAR-03"]


class NarrativeParams(FamilyParams):
    issue: NarIssue = "PQ-PI-NAR-01"


class NarrativeFamily:
    name: str = "prequal.narrative"
    version: str = "1"
    specialist: SpecialistId = PQ_SPECIALIST
    params_model: type[FamilyParams] = NarrativeParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = NarrativeParams.model_validate(params.model_dump())
        if p.issue == "PQ-PI-NAR-01":
            return build_pq_case(
                self,
                seed,
                p,
                case_prefix="pq_nar",
                planted_issue_id=p.issue,
                finding_type="adverse_item",
                criterion_template="litigation_disclosure",
                expected_fields={"undisclosed_litigation": True},
                screen_result="flagged",
                doc_kind="text",
                doc_kwargs={
                    "text": "Questionnaire Part C: Answer 'No litigation'; Note docket CIV-2024-88."
                },
            )
        if p.issue == "PQ-PI-NAR-02":
            return build_pq_case(
                self,
                seed,
                p,
                case_prefix="pq_nar",
                planted_issue_id=p.issue,
                criterion_template="comparable_projects",
                expected_fields={"criterion_status": "unknown"},
                screen_result="insufficient_evidence",
                doc_kind="text",
                doc_kwargs={
                    "text": (
                        "Submitted marketing flyer without owner reference contact or dollar value."
                    )
                },
            )
        return build_pq_case(
            self,
            seed,
            p,
            case_prefix="pq_nar",
            planted_issue_id=p.issue,
            criterion_template="comparable_projects",
            expected_fields={"criterion_status": "flagged"},
            screen_result="flagged",
            doc_kind="text",
            doc_kwargs={
                "text": "Prior comparable projects verified: 2 completed (criteria requires 3)."
            },
        )


FAMILY = NarrativeFamily()
register_family(FAMILY)
