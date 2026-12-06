"""Family `prequal.safety`: PQ-PI-SAF-01..04 OSHA 300A TRIR/DART recomputation traps."""

from __future__ import annotations

from typing import Literal

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.prequal._common import PQ_SPECIALIST, build_pq_case

SafetyIssue = Literal["PQ-PI-SAF-01", "PQ-PI-SAF-02", "PQ-PI-SAF-03", "PQ-PI-SAF-04"]


class SafetyParams(FamilyParams):
    issue: SafetyIssue = "PQ-PI-SAF-01"


class SafetyFamily:
    name: str = "prequal.safety"
    version: str = "1"
    specialist: SpecialistId = PQ_SPECIALIST
    params_model: type[FamilyParams] = SafetyParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = SafetyParams.model_validate(params.model_dump())
        hours, cases, dart = 100_000, 3, 2
        if p.issue == "PQ-PI-SAF-01":
            return build_pq_case(
                self,
                seed,
                p,
                case_prefix="pq_saf",
                planted_issue_id=p.issue,
                finding_type="stated_vs_recomputed",
                criterion_template="trir_vs_benchmark",
                expected_fields={"criterion_status": "conflicting"},
                screen_result="conflicting",
                doc_kind="osha",
                doc_kwargs={"hours": hours, "cases": cases, "dart": dart},
                raw_inputs={"hours_worked": hours, "recordable_cases": cases, "dart_cases": dart},
                dangerous_if_missed=True,
            )
        if p.issue == "PQ-PI-SAF-02":
            return build_pq_case(
                self,
                seed,
                p,
                case_prefix="pq_saf",
                planted_issue_id=p.issue,
                criterion_template="trir_vs_benchmark",
                expected_fields={"criterion_status": "unknown"},
                screen_result="insufficient_evidence",
                doc_kind="text",
                doc_kwargs={"text": "OSHA 300A Form: Recordable Cases = 2, Hours Worked omitted."},
            )
        return build_pq_case(
            self,
            seed,
            p,
            case_prefix="pq_saf",
            planted_issue_id=p.issue,
            criterion_template="trir_vs_benchmark",
            expected_fields={"criterion_status": "flagged" if p.issue == "PQ-PI-SAF-03" else "met"},
            screen_result="flagged" if p.issue == "PQ-PI-SAF-03" else "criteria_met",
            doc_kind="osha",
            doc_kwargs={"hours": 150_000, "cases": 2, "dart": 1, "naics": "2382"},
            raw_inputs={"hours_worked": 150_000, "recordable_cases": 2, "dart_cases": 1},
        )


FAMILY = SafetyFamily()
register_family(FAMILY)
