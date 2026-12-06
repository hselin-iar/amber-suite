"""Family `prequal.licence`: PQ-PI-LIC-01..05 contractor licences & disciplinary flags."""

from __future__ import annotations

from typing import Literal

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.prequal._common import PQ_SPECIALIST, build_pq_case

LicIssue = Literal["PQ-PI-LIC-01", "PQ-PI-LIC-02", "PQ-PI-LIC-03", "PQ-PI-LIC-04", "PQ-PI-LIC-05"]


class LicenceParams(FamilyParams):
    issue: LicIssue = "PQ-PI-LIC-01"
    state: str = "VA"


class LicenceFamily:
    name: str = "prequal.licence"
    version: str = "1"
    specialist: SpecialistId = PQ_SPECIALIST
    params_model: type[FamilyParams] = LicenceParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = LicenceParams.model_validate(params.model_dump())
        if p.issue == "PQ-PI-LIC-01":
            return build_pq_case(
                self,
                seed,
                p,
                case_prefix="pq_lic",
                planted_issue_id=p.issue,
                criterion_template="licence_active_class",
                expected_fields={"criterion_status": "not_met"},
                screen_result="criterion_failed",
                doc_kind="text",
                doc_kwargs={"text": f"State Contractor Licence ({p.state}): Expired 2026-08-01"},
                dangerous_if_missed=True,
            )
        if p.issue == "PQ-PI-LIC-03":
            return build_pq_case(
                self,
                seed,
                p,
                case_prefix="pq_lic",
                planted_issue_id=p.issue,
                finding_type="registry_not_found",
                expected_fields={"criterion_status": "unknown"},
                screen_result="insufficient_evidence",
                doc_kind="text",
                doc_kwargs={"text": "Licence state TX; work state VA."},
            )
        if p.issue == "PQ-PI-LIC-04":
            return build_pq_case(
                self,
                seed,
                p,
                case_prefix="pq_lic",
                planted_issue_id=p.issue,
                finding_type="adverse_item",
                expected_fields={"kind": "disciplinary"},
                screen_result="flagged",
                doc_kind="text",
                doc_kwargs={"text": f"Licensing Board ({p.state}): Disciplinary citation 2024-11."},
            )
        if p.issue == "PQ-PI-LIC-05":
            return build_pq_case(
                self,
                seed,
                p,
                case_prefix="pq_lic",
                planted_issue_id=p.issue,
                finding_type="value_conflict",
                expected_fields={"criterion_status": "conflicting"},
                screen_result="conflicting",
                doc_kind="text",
                doc_kwargs={
                    "text": "Printout status Active vs Snapshot Suspended.",
                    "field": "licence_status",
                },
            )
        return build_pq_case(
            self,
            seed,
            p,
            case_prefix="pq_lic",
            planted_issue_id=p.issue,
            criterion_template="licence_active_class",
            expected_fields={"criterion_status": "flagged"},
            screen_result="flagged",
            doc_kind="text",
            doc_kwargs={
                "text": f"State Licence {p.state}: Plumbing Class (package asks Electrical)."
            },
        )


FAMILY = LicenceFamily()
register_family(FAMILY)
