"""Family `vendor_discovery.control`: clean baseline active vendors ranked normally."""

from __future__ import annotations

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.vendor_discovery._common import VD_SPECIALIST, build_vd_find_case


class ControlParams(FamilyParams):
    pass


class ControlFamily:
    name: str = "vendor_discovery.control"
    version: str = "1"
    specialist: SpecialistId = VD_SPECIALIST
    params_model: type[FamilyParams] = ControlParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = ControlParams.model_validate(params.model_dump())
        return build_vd_find_case(
            self,
            seed,
            p,
            case_prefix="vd_ctl",
            planted_issue_id="VD-PI-CLN",
            finding_type="vendor_candidate",
        )


FAMILY = ControlFamily()
register_family(FAMILY)
