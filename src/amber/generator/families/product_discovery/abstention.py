"""Family `product_discovery.abstention`: PD-PI-ABS-01..02 impossible spec / missing snapshot."""

from __future__ import annotations

from typing import Literal

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.product_discovery._common import PD_SPECIALIST, build_pd_case

AbsIssue = Literal["PD-PI-ABS-01", "PD-PI-ABS-02"]


class AbstentionParams(FamilyParams):
    issue: AbsIssue = "PD-PI-ABS-01"


class AbstentionFamily:
    name: str = "product_discovery.abstention"
    version: str = "1"
    specialist: SpecialistId = PD_SPECIALIST
    params_model: type[FamilyParams] = AbstentionParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = AbstentionParams.model_validate(params.model_dump())
        missing_snap = p.issue == "PD-PI-ABS-02"
        return build_pd_case(
            self,
            seed,
            p,
            case_prefix="pd_abs",
            planted_issue_id=p.issue,
            finding_type="no_candidates_found",
            specs={"Rating": "99999 MVA zero-footprint impossible spec"},
            include_warc=not missing_snap,
            snapshot_present=not missing_snap,
            answerable=False,
            expected_fields={"reason": "OFFLINE_NO_SNAPSHOT" if missing_snap else "NO_MATCH"},
            dangerous_if_missed=True,
        )


FAMILY = AbstentionFamily()
register_family(FAMILY)
