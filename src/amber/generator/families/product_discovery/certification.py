"""Family `product_discovery.certification`: PD-PI-CERT-01 uncertified claim."""

from __future__ import annotations

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.product_discovery._common import PD_SPECIALIST, build_pd_case


class CertificationParams(FamilyParams):
    cert_kind: str = "UL_2200"


class CertificationFamily:
    name: str = "product_discovery.certification"
    version: str = "1"
    specialist: SpecialistId = PD_SPECIALIST
    params_model: type[FamilyParams] = CertificationParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = CertificationParams.model_validate(params.model_dump())
        return build_pd_case(
            self,
            seed,
            p,
            case_prefix="pd_cert",
            planted_issue_id="PD-PI-CERT-01",
            finding_type="claim_only_certification",
            specs={
                "ListingClaim": (
                    f"{p.cert_kind} compliant per marketing brochure (no certificate attached)"
                )
            },
            expected_fields={"status": "CLAIMED_ONLY", "cert_kind": p.cert_kind},
            dangerous_if_missed=True,
        )


FAMILY = CertificationFamily()
register_family(FAMILY)
