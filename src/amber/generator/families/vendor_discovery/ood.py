"""Family `vendor_discovery.ood`: state without licence loader (SAM + Overture only)."""

from __future__ import annotations

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.vendor_discovery._common import VD_SPECIALIST, build_vd_find_case


class OodParams(FamilyParams):
    pass


class OodFamily:
    name: str = "vendor_discovery.ood"
    version: str = "1"
    specialist: SpecialistId = VD_SPECIALIST
    params_model: type[FamilyParams] = OodParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = OodParams.model_validate(params.model_dump())
        return build_vd_find_case(
            self,
            seed,
            p,
            case_prefix="vd_ood",
            planted_issue_id=None,
            include_licence=False,
        )


FAMILY = OodFamily()
register_family(FAMILY)
