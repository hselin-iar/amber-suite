"""Family `vendor_discovery.recheck`: VD-PI-RCK-01..03 stored-entity status/redirect recheck."""

from __future__ import annotations

from typing import Literal

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.vendor_discovery._common import (
    VD_SPECIALIST,
    build_vd_recheck_case,
)

RecheckIssue = Literal["VD-PI-RCK-01", "VD-PI-RCK-02", "VD-PI-RCK-03"]


class RecheckParams(FamilyParams):
    issue: RecheckIssue = "VD-PI-RCK-01"


class RecheckFamily:
    name: str = "vendor_discovery.recheck"
    version: str = "1"
    specialist: SpecialistId = VD_SPECIALIST
    params_model: type[FamilyParams] = RecheckParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = RecheckParams.model_validate(params.model_dump())
        ftype = "entity_redirect" if p.issue == "VD-PI-RCK-03" else "entity_status_changed"
        return build_vd_recheck_case(
            self,
            seed,
            p,
            case_prefix="vd_rck",
            planted_issue_id=p.issue,
            finding_type=ftype,  # type: ignore[arg-type]
        )


FAMILY = RecheckFamily()
register_family(FAMILY)
