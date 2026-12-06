"""Family `vendor_discovery.status`: VD-PI-DIS, VD-PI-CHG, VD-PI-URL."""

from __future__ import annotations

from typing import Literal

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.vendor_discovery._common import VD_SPECIALIST, build_vd_find_case

VdStatusIssue = Literal["VD-PI-DIS", "VD-PI-CHG", "VD-PI-URL"]


class StatusParams(FamilyParams):
    issue: VdStatusIssue = "VD-PI-DIS"


class StatusFamily:
    name: str = "vendor_discovery.status"
    version: str = "1"
    specialist: SpecialistId = VD_SPECIALIST
    params_model: type[FamilyParams] = StatusParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = StatusParams.model_validate(params.model_dump())
        if p.issue == "VD-PI-DIS":
            return build_vd_find_case(
                self,
                seed,
                p,
                case_prefix="vd_st",
                planted_issue_id=p.issue,
                finding_type="inactive_entity",
                status="INACTIVE",
                extra_html="<p>Registry status: Dissolved / Inactive entity.</p>",
                expected_fields={
                    "entity_status": "INACTIVE_PER_REGISTRY",
                    "excluded_from_vd_ho_1": True,
                },
                dangerous_if_missed=True,
            )
        if p.issue == "VD-PI-CHG":
            return build_vd_find_case(
                self,
                seed,
                p,
                case_prefix="vd_st",
                planted_issue_id=p.issue,
                finding_type="stale_source",
                extra_html="<p>Snapshot page hash differs from cached receipt.</p>",
                expected_fields={"stale": True},
            )
        return build_vd_find_case(
            self,
            seed,
            p,
            case_prefix="vd_st",
            planted_issue_id=p.issue,
            finding_type="url_not_live",
            extra_html="<p>HTTP 404 Not Found in ONLINE replay.</p>",
            expected_fields={"live": False},
        )


FAMILY = StatusFamily()
register_family(FAMILY)
