"""Family `lead_time.f9_unanswerable`: unanswerable cases requiring clean abstention."""

from __future__ import annotations

from typing import Literal

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams, GoldRow
from amber.generator.families import register_family
from amber.generator.families.lead_time._common import LEAD_SPECIALIST, build_lt_case

UnanswerableIssue = Literal[
    "LT-PI-NO-EVIDENCE",
    "LT-PI-NO-SNAPSHOT",
    "LT-PI-VARIANT",
    "LT-PI-NO-PAIR",
]


class F9UnanswerableParams(FamilyParams):
    issue: UnanswerableIssue = "LT-PI-NO-EVIDENCE"


class F9UnanswerableFamily:
    name: str = "lead_time.f9_unanswerable"
    version: str = "1"
    specialist: SpecialistId = LEAD_SPECIALIST
    params_model: type[FamilyParams] = F9UnanswerableParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = F9UnanswerableParams.model_validate(params.model_dump())
        no_snap = p.issue == "LT-PI-NO-SNAPSHOT"
        return build_lt_case(
            self,
            seed,
            p,
            case_prefix="lt_f9",
            planted_issue_id=p.issue,
            include_quote=(p.issue in {"LT-PI-VARIANT", "LT-PI-NO-PAIR"}),
            include_snapshot=not no_snap and p.issue not in {"LT-PI-NO-EVIDENCE"},
            lead_phrase=(
                "16 weeks unspecified event"
                if p.issue == "LT-PI-NO-PAIR"
                else "500 kW custom breaker (kVA variant ambiguous)"
            ),
            override_gold_rows=[
                GoldRow(
                    subject_key=f"SK-ABSTAIN-{seed:04d}",
                    finding_type="abstained",
                    planted_issue_id=p.issue,
                    dangerous_if_missed=True,
                )
            ],
            answerable=False,
        )


FAMILY = F9UnanswerableFamily()
register_family(FAMILY)
