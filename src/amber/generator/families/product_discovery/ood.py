"""Family `product_discovery.ood`: unseen brochure/table datasheet styles (held-out/OOD)."""

from __future__ import annotations

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.product_discovery._common import PD_SPECIALIST, build_pd_case


class OodParams(FamilyParams):
    pass


class OodFamily:
    name: str = "product_discovery.ood"
    version: str = "1"
    specialist: SpecialistId = PD_SPECIALIST
    params_model: type[FamilyParams] = OodParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = OodParams.model_validate(params.model_dump())
        return build_pd_case(
            self,
            seed,
            p,
            case_prefix="pd_ood",
            planted_issue_id=None,
            layout="brochure",
        )


FAMILY = OodFamily()
register_family(FAMILY)
