"""Family `product_discovery.delivery`: PD-PI-DL-01 optimistic maker lead-time claim."""

from __future__ import annotations

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.product_discovery._common import PD_SPECIALIST, build_pd_case


class DeliveryParams(FamilyParams):
    weeks: int = 4


class DeliveryFamily:
    name: str = "product_discovery.delivery"
    version: str = "1"
    specialist: SpecialistId = PD_SPECIALIST
    params_model: type[FamilyParams] = DeliveryParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = DeliveryParams.model_validate(params.model_dump())
        return build_pd_case(
            self,
            seed,
            p,
            case_prefix="pd_dl",
            planted_issue_id="PD-PI-DL-01",
            finding_type="delivery_claim_flag",
            specs={
                "LeadTimeClaim": f"{p.weeks} weeks ARO (market basis 24 weeks)",
                "Rating": "500 kVA",
            },
            expected_fields={"claimed_weeks": p.weeks, "pd_ho_2_eligible": True},
        )


FAMILY = DeliveryFamily()
register_family(FAMILY)
