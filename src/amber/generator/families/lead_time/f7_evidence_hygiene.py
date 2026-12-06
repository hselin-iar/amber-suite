"""Family `lead_time.f7_evidence_hygiene`: repost, window, open-ended, inconsistent, attribution."""

from __future__ import annotations

from typing import Literal

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.lead_time._common import LEAD_SPECIALIST, build_lt_case
from amber.generator.families.lead_time.pages import PageVariant

HygieneIssue = Literal[
    "LT-PI-REPOST",
    "LT-PI-OUT-OF-WINDOW",
    "LT-PI-OPEN-ENDED",
    "LT-PI-INCONSISTENT",
    "LT-PI-ATTRIBUTION",
]
_VARIANTS: dict[HygieneIssue, PageVariant] = {
    "LT-PI-REPOST": "repost",
    "LT-PI-OUT-OF-WINDOW": "out_of_window",
    "LT-PI-OPEN-ENDED": "open_ended",
    "LT-PI-INCONSISTENT": "inconsistent",
    "LT-PI-ATTRIBUTION": "attribution",
}


class F7EvidenceHygieneParams(FamilyParams):
    issue: HygieneIssue = "LT-PI-REPOST"


class F7EvidenceHygieneFamily:
    name: str = "lead_time.f7_evidence_hygiene"
    version: str = "1"
    specialist: SpecialistId = LEAD_SPECIALIST
    params_model: type[FamilyParams] = F7EvidenceHygieneParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = F7EvidenceHygieneParams.model_validate(params.model_dump())
        return build_lt_case(
            self,
            seed,
            p,
            case_prefix="lt_f7",
            planted_issue_id=p.issue,
            page_variant=_VARIANTS[p.issue],
        )


FAMILY = F7EvidenceHygieneFamily()
register_family(FAMILY)
