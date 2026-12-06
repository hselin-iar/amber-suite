"""Family `prequal.ood`: carrier-custom COI and out-of-distribution forms."""

from __future__ import annotations

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.prequal._common import PQ_SPECIALIST, build_pq_case


class OodParams(FamilyParams):
    pass


class OodFamily:
    name: str = "prequal.ood"
    version: str = "1"
    specialist: SpecialistId = PQ_SPECIALIST
    params_model: type[FamilyParams] = OodParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = OodParams.model_validate(params.model_dump())
        return build_pq_case(
            self,
            seed,
            p,
            case_prefix="pq_ood",
            planted_issue_id=None,
            doc_kind="coi",
            doc_kwargs={"edition": "CUSTOM-CARRIER-OOD"},
        )


FAMILY = OodFamily()
register_family(FAMILY)
