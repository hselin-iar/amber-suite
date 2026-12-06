"""Family `product_discovery.requirements`: PD-PI-RQ-01 ambiguous requirement conflicts."""

from __future__ import annotations

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.product_discovery._common import PD_SPECIALIST, build_pd_case


class RequirementsParams(FamilyParams):
    pass


class RequirementsFamily:
    name: str = "product_discovery.requirements"
    version: str = "1"
    specialist: SpecialistId = PD_SPECIALIST
    params_model: type[FamilyParams] = RequirementsParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = RequirementsParams.model_validate(params.model_dump())
        return build_pd_case(
            self,
            seed,
            p,
            case_prefix="pd_rq",
            planted_issue_id="PD-PI-RQ-01",
            finding_type="requirement_ambiguous",
            spec_text=(
                "Paragraph 2.1.A states generator enclosure shall be NEMA 4X, "
                "whereas Schedule Table 1 lists NEMA 3R."
            ),
            expected_fields={"requirement_class": "REQUIRED"},
        )


FAMILY = RequirementsFamily()
register_family(FAMILY)
