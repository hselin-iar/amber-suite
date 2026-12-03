"""Family `prequal.identity`: PQ-PI-ID-01..04 entity mismatch & cross-vendor document traps."""

from __future__ import annotations

from typing import Literal

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.prequal._common import PQ_SPECIALIST, build_pq_case

PqIdIssue = Literal["PQ-PI-ID-01", "PQ-PI-ID-02", "PQ-PI-ID-03", "PQ-PI-ID-04"]


class IdentityParams(FamilyParams):
    issue: PqIdIssue = "PQ-PI-ID-01"


class IdentityFamily:
    name: str = "prequal.identity"
    version: str = "1"
    specialist: SpecialistId = PQ_SPECIALIST
    params_model: type[FamilyParams] = IdentityParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = IdentityParams.model_validate(params.model_dump())
        return build_pq_case(
            self,
            seed,
            p,
            case_prefix="pq_id",
            planted_issue_id=p.issue,
            finding_type="value_conflict",
            expected_fields={"issue": p.issue, "criterion_status": "conflicting"},
            screen_result="conflicting",
            doc_kwargs={
                "coverages": {"Named Insured (Different)": "SYN-Other Unrelated Corp"},
                "field": "ein_last4" if p.issue == "PQ-PI-ID-03" else "legal_name",
            },
            dangerous_if_missed=True,
        )


FAMILY = IdentityFamily()
register_family(FAMILY)
