"""Family `prequal.emr`: PQ-PI-EMR-01..07 mod factors, multi-year, Virginia restriction."""

from __future__ import annotations

from typing import Literal

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.prequal._common import PQ_SPECIALIST, build_pq_case

EmrIssue = Literal[
    "PQ-PI-EMR-01",
    "PQ-PI-EMR-02",
    "PQ-PI-EMR-03",
    "PQ-PI-EMR-04",
    "PQ-PI-EMR-05",
    "PQ-PI-EMR-06",
    "PQ-PI-EMR-07",
]


class EmrParams(FamilyParams):
    issue: EmrIssue = "PQ-PI-EMR-01"


class EmrFamily:
    name: str = "prequal.emr"
    version: str = "1"
    specialist: SpecialistId = PQ_SPECIALIST
    params_model: type[FamilyParams] = EmrParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = EmrParams.model_validate(params.model_dump())
        if p.issue == "PQ-PI-EMR-07":
            return build_pq_case(
                self,
                seed,
                p,
                case_prefix="pq_emr",
                planted_issue_id=p.issue,
                finding_type="criterion_restricted",
                criterion_template="emr_band",
                expected_fields={"criterion_status": "not_assessed", "work_state": "VA"},
                doc_kind="emr",
            )
        if p.issue == "PQ-PI-EMR-05":
            return build_pq_case(
                self,
                seed,
                p,
                case_prefix="pq_emr",
                planted_issue_id=p.issue,
                finding_type="value_conflict",
                criterion_template="emr_band",
                expected_fields={"criterion_status": "conflicting"},
                screen_result="conflicting",
                doc_kind="emr",
                doc_kwargs={"mod_by_year": {2025: "0.95", 2026: "1.18"}, "field": "emr"},
            )
        if p.issue == "PQ-PI-EMR-06":
            return build_pq_case(
                self,
                seed,
                p,
                case_prefix="pq_emr",
                planted_issue_id=p.issue,
                criterion_template="emr_band",
                expected_fields={"criterion_status": "unknown"},
                screen_result="insufficient_evidence",
                doc_kind="text",
                doc_kwargs={"text": "Carrier Notice: New entity — not yet rated for EMR."},
            )
        mods = {
            "PQ-PI-EMR-01": ({2026: "1.02"}, "flagged"),
            "PQ-PI-EMR-02": ({2026: "0.98"}, "met"),
            "PQ-PI-EMR-03": ({2026: "1.00"}, "met"),
            "PQ-PI-EMR-04": ({2024: "1.28", 2025: "0.86", 2026: "0.85"}, "flagged"),
        }[p.issue]
        return build_pq_case(
            self,
            seed,
            p,
            case_prefix="pq_emr",
            planted_issue_id=p.issue,
            criterion_template="emr_band",
            expected_fields={"criterion_status": mods[1]},
            screen_result="flagged" if mods[1] == "flagged" else "criteria_met",
            doc_kind="emr",
            doc_kwargs={"mod_by_year": mods[0]},
            raw_inputs={"mod_by_year": {str(k): v for k, v in mods[0].items()}},
        )


FAMILY = EmrFamily()
register_family(FAMILY)
