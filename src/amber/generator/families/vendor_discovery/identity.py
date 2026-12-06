"""Family `vendor_discovery.identity`: VD-PI-LOOK, ABBR, TRN, BRN, BRD, DUP, ALI."""

from __future__ import annotations

from typing import Literal

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.vendor_discovery._common import VD_SPECIALIST, build_vd_find_case

VdIdentityIssue = Literal[
    "VD-PI-LOOK",
    "VD-PI-ABBR",
    "VD-PI-TRN",
    "VD-PI-BRN",
    "VD-PI-BRD",
    "VD-PI-DUP",
    "VD-PI-ALI",
]


class IdentityParams(FamilyParams):
    issue: VdIdentityIssue = "VD-PI-LOOK"


class IdentityFamily:
    name: str = "vendor_discovery.identity"
    version: str = "1"
    specialist: SpecialistId = VD_SPECIALIST
    params_model: type[FamilyParams] = IdentityParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = IdentityParams.model_validate(params.model_dump())
        if p.issue == "VD-PI-ABBR":
            return build_vd_find_case(
                self,
                seed,
                p,
                case_prefix="vd_id",
                planted_issue_id=p.issue,
                finding_type="possible_duplicate",
                extra_html="<p>Also known as SYN Contracting Associates Inc (DBA).</p>",
                expected_fields={"merge_allowed": True},
            )
        if p.issue == "VD-PI-DUP":
            return build_vd_find_case(
                self,
                seed,
                p,
                case_prefix="vd_id",
                planted_issue_id=p.issue,
                finding_type="identity_conflict",
                extra_html=(
                    "<p>Listing matched two conflicting SOS records: SYN-VA-1 and SYN-VA-2.</p>"
                ),
                expected_fields={"identity_status": "CONFLICT"},
                dangerous_if_missed=True,
            )
        return build_vd_find_case(
            self,
            seed,
            p,
            case_prefix="vd_id",
            planted_issue_id=p.issue,
            finding_type="vendor_candidate",
            extra_html=f"<p>Identity scenario {p.issue}: keep separate entities unmerged.</p>",
            expected_fields={"issue": p.issue, "merged": False},
        )


FAMILY = IdentityFamily()
register_family(FAMILY)
