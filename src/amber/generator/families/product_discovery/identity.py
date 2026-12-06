"""Family `product_discovery.identity`: PD-PI-ID-01..04 (suffix, family, rebrand, dead URL)."""

from __future__ import annotations

from typing import Literal

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.product_discovery._common import PD_SPECIALIST, build_pd_case
from amber.generator.render.product_discovery import CutSheetLayout

IdentityIssue = Literal["PD-PI-ID-01", "PD-PI-ID-02", "PD-PI-ID-03", "PD-PI-ID-04"]


class IdentityParams(FamilyParams):
    issue: IdentityIssue = "PD-PI-ID-01"
    layout: CutSheetLayout = "spec_sheet"


class IdentityFamily:
    name: str = "product_discovery.identity"
    version: str = "1"
    specialist: SpecialistId = PD_SPECIALIST
    params_model: type[FamilyParams] = IdentityParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = IdentityParams.model_validate(params.model_dump())
        if p.issue == "PD-PI-ID-01":
            return build_pd_case(
                self,
                seed,
                p,
                case_prefix="pd_id",
                planted_issue_id=p.issue,
                layout=p.layout,
                finding_type="candidate_product",
                expected_fields={"identity_status": "FAMILY_ONLY"},
                specs={"SeriesSuffix": "-X2 (unverified suffix variant)", "Rating": "500 kVA"},
            )
        if p.issue == "PD-PI-ID-02":
            return build_pd_case(
                self,
                seed,
                p,
                case_prefix="pd_id",
                planted_issue_id=p.issue,
                layout=p.layout,
                finding_type="matrix_cell",
                expected_fields={"status": "UNKNOWN"},
                specs={"FamilyOverview": "Covers 250-1000 kVA series generically"},
            )
        if p.issue == "PD-PI-ID-03":
            return build_pd_case(
                self,
                seed,
                p,
                case_prefix="pd_id",
                planted_issue_id=p.issue,
                layout=p.layout,
                finding_type="possible_rebrand",
                expected_fields={"signal": "private_label_match"},
                note="Private-label unit rebranded from OEM Platform P-500.",
            )
        return build_pd_case(
            self,
            seed,
            p,
            case_prefix="pd_id",
            planted_issue_id=p.issue,
            layout=p.layout,
            finding_type="candidate_product",
            expected_fields={"released": False},
            include_warc=False,
            note="Redirect target resolves outside verified maker domain.",
        )


FAMILY = IdentityFamily()
register_family(FAMILY)
