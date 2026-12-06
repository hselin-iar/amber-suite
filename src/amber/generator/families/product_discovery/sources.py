"""Family `product_discovery.sources`: PD-PI-SRC-01 robots/terms/login gated sources."""

from __future__ import annotations

from typing import Literal

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.product_discovery._common import PD_SPECIALIST, build_pd_case

RobotsState = Literal["robots_disallow", "robots_5xx", "login_wall"]


class SourcesParams(FamilyParams):
    state: RobotsState = "robots_disallow"


class SourcesFamily:
    name: str = "product_discovery.sources"
    version: str = "1"
    specialist: SpecialistId = PD_SPECIALIST
    params_model: type[FamilyParams] = SourcesParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = SourcesParams.model_validate(params.model_dump())
        return build_pd_case(
            self,
            seed,
            p,
            case_prefix="pd_src",
            planted_issue_id="PD-PI-SRC-01",
            finding_type="human_lookup_required",
            include_warc=False,
            note=f"Source gate state: {p.state}",
            expected_fields={"reason": "TERMS_RESTRICTED", "state": p.state},
        )


FAMILY = SourcesFamily()
register_family(FAMILY)
