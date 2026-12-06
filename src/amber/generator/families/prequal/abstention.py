"""Family `prequal.abstention`: PQ-PI-ABS-01..02 unassessable/unreadable abstentions."""

from __future__ import annotations

from typing import Literal

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.prequal._common import PQ_SPECIALIST, build_pq_case

PqAbsIssue = Literal["PQ-PI-ABS-01", "PQ-PI-ABS-02"]


class AbstentionParams(FamilyParams):
    issue: PqAbsIssue = "PQ-PI-ABS-01"


class AbstentionFamily:
    name: str = "prequal.abstention"
    version: str = "1"
    specialist: SpecialistId = PQ_SPECIALIST
    params_model: type[FamilyParams] = AbstentionParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = AbstentionParams.model_validate(params.model_dump())
        return build_pq_case(
            self,
            seed,
            p,
            case_prefix="pq_abs",
            planted_issue_id=p.issue,
            finding_type="not_assessed",
            expected_fields={"criterion_status": "not_assessed"},
            screen_result="insufficient_evidence",
            include_documents=(p.issue == "PQ-PI-ABS-02"),
            doc_kind="text",
            doc_kwargs={"text": "UNREADABLE CORRUPT BINARY STREAM"},
            answerable=False,
            dangerous_if_missed=True,
        )


FAMILY = AbstentionFamily()
register_family(FAMILY)
