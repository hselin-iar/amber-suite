"""Family `vendor_discovery.role`: VD-PI-FAK (fake authorized), SEO, MKT."""

from __future__ import annotations

from typing import Literal

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.vendor_discovery._common import VD_SPECIALIST, build_vd_find_case

VdRoleIssue = Literal["VD-PI-FAK", "VD-PI-SEO", "VD-PI-MKT"]


class RoleParams(FamilyParams):
    issue: VdRoleIssue = "VD-PI-FAK"


class RoleFamily:
    name: str = "vendor_discovery.role"
    version: str = "1"
    specialist: SpecialistId = VD_SPECIALIST
    params_model: type[FamilyParams] = RoleParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = RoleParams.model_validate(params.model_dump())
        if p.issue == "VD-PI-FAK":
            return build_vd_find_case(
                self,
                seed,
                p,
                case_prefix="vd_role",
                planted_issue_id=p.issue,
                finding_type="role_unverified",
                extra_html=(
                    "<p>Self-claimed authorized factory dealer without OEM confirmation.</p>"
                ),
                expected_fields={"role": "DISTRIBUTOR_UNVERIFIED"},
                dangerous_if_missed=True,
            )
        label = (
            "SEO aggregator directory" if p.issue == "VD-PI-SEO" else "Online marketplace listing"
        )
        return build_vd_find_case(
            self,
            seed,
            p,
            case_prefix="vd_role",
            planted_issue_id=p.issue,
            finding_type="vendor_lead_unranked",
            extra_html=f"<p>Source channel: {label} (uncorroborated lead).</p>",
            expected_fields={"unranked_only": True, "issue": p.issue},
        )


FAMILY = RoleFamily()
register_family(FAMILY)
