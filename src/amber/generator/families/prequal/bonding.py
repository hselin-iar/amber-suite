"""Family `prequal.bonding`: PQ-PI-BND-01..05 surety limits, broker letters, stale dates."""

from __future__ import annotations

from typing import Literal

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.prequal._common import PQ_SPECIALIST, build_pq_case

BondIssue = Literal["PQ-PI-BND-01", "PQ-PI-BND-02", "PQ-PI-BND-03", "PQ-PI-BND-04", "PQ-PI-BND-05"]


class BondingParams(FamilyParams):
    issue: BondIssue = "PQ-PI-BND-01"


class BondingFamily:
    name: str = "prequal.bonding"
    version: str = "1"
    specialist: SpecialistId = PQ_SPECIALIST
    params_model: type[FamilyParams] = BondingParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = BondingParams.model_validate(params.model_dump())
        if p.issue == "PQ-PI-BND-01":
            return build_pq_case(
                self,
                seed,
                p,
                case_prefix="pq_bnd",
                planted_issue_id=p.issue,
                finding_type="value_conflict",
                criterion_template="bonding_single",
                expected_fields={"criterion_status": "conflicting"},
                screen_result="conflicting",
                doc_kind="bond",
                doc_kwargs={"single": "2000000", "field": "single_limit_usd"},
            )
        if p.issue == "PQ-PI-BND-04":
            return build_pq_case(
                self,
                seed,
                p,
                case_prefix="pq_bnd",
                planted_issue_id=p.issue,
                finding_type="document_missing",
                criterion_template="bonding_single",
                expected_fields={"criterion_status": "unknown"},
                screen_result="insufficient_evidence",
                include_documents=False,
            )
        if p.issue == "PQ-PI-BND-05":
            return build_pq_case(
                self,
                seed,
                p,
                case_prefix="pq_bnd",
                planted_issue_id=p.issue,
                finding_type="document_stale",
                criterion_template="bonding_single",
                expected_fields={"criterion_status": "stale"},
                screen_result="insufficient_evidence",
                doc_kind="bond",
                doc_kwargs={"letter_date": "2026-08-01"},
            )
        return build_pq_case(
            self,
            seed,
            p,
            case_prefix="pq_bnd",
            planted_issue_id=p.issue,
            criterion_template="bonding_single",
            expected_fields={"criterion_status": "flagged"},
            screen_result="flagged",
            doc_kind="bond",
            doc_kwargs={
                "issuer_kind": "broker" if p.issue == "PQ-PI-BND-02" else "surety",
                "single": "1500000" if p.issue == "PQ-PI-BND-03" else "3000000",
            },
        )


FAMILY = BondingFamily()
register_family(FAMILY)
