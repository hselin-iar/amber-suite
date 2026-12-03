"""Family `vendor_discovery.coverage`: VD-PI-ABS, VD-PI-BOR, VD-PI-EMP, VD-PI-TRM."""

from __future__ import annotations

from typing import Literal

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.vendor_discovery._common import VD_SPECIALIST, build_vd_find_case

VdCoverageIssue = Literal["VD-PI-ABS", "VD-PI-BOR", "VD-PI-EMP", "VD-PI-TRM"]


class CoverageParams(FamilyParams):
    issue: VdCoverageIssue = "VD-PI-ABS"


class CoverageFamily:
    name: str = "vendor_discovery.coverage"
    version: str = "1"
    specialist: SpecialistId = VD_SPECIALIST
    params_model: type[FamilyParams] = CoverageParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = CoverageParams.model_validate(params.model_dump())
        if p.issue == "VD-PI-ABS":
            return build_vd_find_case(
                self,
                seed,
                p,
                case_prefix="vd_cov",
                planted_issue_id=p.issue,
                finding_type="registry_coverage_note",
                expected_fields={"absent_from_federal": True, "rank_penalty": 0},
            )
        if p.issue == "VD-PI-BOR":
            return build_vd_find_case(
                self,
                seed,
                p,
                case_prefix="vd_cov",
                planted_issue_id=p.issue,
                finding_type="vendor_candidate",
                extra_html="<p>Branch located 158 km from project anchor (border band).</p>",
                expected_fields={"border": True},
            )
        if p.issue == "VD-PI-EMP":
            return build_vd_find_case(
                self,
                seed,
                p,
                case_prefix="vd_cov",
                planted_issue_id=p.issue,
                finding_type="radius_shortfall",
                answerable=False,
                expected_fields={"abstained": True},
                dangerous_if_missed=True,
            )
        return build_vd_find_case(
            self,
            seed,
            p,
            case_prefix="vd_cov",
            planted_issue_id=p.issue,
            finding_type="terms_restricted_source",
            extra_html="<p>Maker locator terms prohibit automation.</p>",
            expected_fields={"human_lookup_required": True},
        )


FAMILY = CoverageFamily()
register_family(FAMILY)
