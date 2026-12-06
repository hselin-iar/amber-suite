"""Family `prequal.financial`: PQ-PI-FIN-01..03 statement age, assurance type, ratio boundaries."""

from __future__ import annotations

from typing import Literal

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.prequal._common import PQ_SPECIALIST, build_pq_case

FinIssue = Literal["PQ-PI-FIN-01", "PQ-PI-FIN-02", "PQ-PI-FIN-03"]


class FinancialParams(FamilyParams):
    issue: FinIssue = "PQ-PI-FIN-01"


class FinancialFamily:
    name: str = "prequal.financial"
    version: str = "1"
    specialist: SpecialistId = PQ_SPECIALIST
    params_model: type[FamilyParams] = FinancialParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = FinancialParams.model_validate(params.model_dump())
        raw = {
            "current_assets": "1500000",
            "current_liabilities": "1000000",
            "total_liabilities": "1800000",
            "equity": "1000000",
        }
        if p.issue == "PQ-PI-FIN-01":
            return build_pq_case(
                self,
                seed,
                p,
                case_prefix="pq_fin",
                planted_issue_id=p.issue,
                finding_type="document_stale",
                criterion_template="fin_statement_type_age",
                expected_fields={"criterion_status": "stale"},
                screen_result="insufficient_evidence",
                doc_kind="text",
                doc_kwargs={
                    "text": "Audited Financial Statement dated 2025-07-01 (16 months old)."
                },
                raw_inputs=raw,
            )
        if p.issue == "PQ-PI-FIN-02":
            return build_pq_case(
                self,
                seed,
                p,
                case_prefix="pq_fin",
                planted_issue_id=p.issue,
                criterion_template="fin_statement_type_age",
                expected_fields={"criterion_status": "unknown"},
                screen_result="insufficient_evidence",
                doc_kind="text",
                doc_kwargs={"text": "Compiled Financial Statement 2026-09-30 (reviewed required)."},
                raw_inputs=raw,
            )
        return build_pq_case(
            self,
            seed,
            p,
            case_prefix="pq_fin",
            planted_issue_id=p.issue,
            criterion_template="working_capital_ratio",
            expected_fields={"criterion_status": "met"},
            screen_result="criteria_met",
            doc_kind="text",
            doc_kwargs={
                "text": "Reviewed Balance Sheet: Current Assets $1.5M, Current Liab $1.0M."
            },
            raw_inputs=raw,
        )


FAMILY = FinancialFamily()
register_family(FAMILY)
