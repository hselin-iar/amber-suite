"""Family `product_discovery.revisions`: PD-PI-REV-01..02 conflicting/stale cut-sheets."""

from __future__ import annotations

from typing import Literal

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.product_discovery._common import PD_SPECIALIST, build_pd_case

RevIssue = Literal["PD-PI-REV-01", "PD-PI-REV-02"]


class RevisionsParams(FamilyParams):
    issue: RevIssue = "PD-PI-REV-01"


class RevisionsFamily:
    name: str = "product_discovery.revisions"
    version: str = "1"
    specialist: SpecialistId = PD_SPECIALIST
    params_model: type[FamilyParams] = RevisionsParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = RevisionsParams.model_validate(params.model_dump())
        if p.issue == "PD-PI-REV-01":
            return build_pd_case(
                self,
                seed,
                p,
                case_prefix="pd_rev",
                planted_issue_id=p.issue,
                finding_type="evidence_conflict",
                revision="Rev A (2025-05-01) vs Rev B (2026-09-01)",
                specs={"Rating": "450 kVA (Rev A) / 500 kVA (Rev B)"},
                expected_fields={"status": "CONFLICT_VALUE"},
            )
        return build_pd_case(
            self,
            seed,
            p,
            case_prefix="pd_rev",
            planted_issue_id=p.issue,
            finding_type="stale_maker_document",
            revision="Rev 2019-03 (Archived)",
            expected_fields={"stale": True},
        )


FAMILY = RevisionsFamily()
register_family(FAMILY)
