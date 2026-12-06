"""Family `vendor_discovery.resolve`: VD-PI-RES-01..05 entity resolution tests."""

from __future__ import annotations

from typing import Literal

from amber.core.contract.base import SpecialistId
from amber.generator import names
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.vendor_discovery._common import (
    VD_SPECIALIST,
    build_vd_resolve_case,
)

ResolveIssue = Literal[
    "VD-PI-RES-01",
    "VD-PI-RES-02",
    "VD-PI-RES-03",
    "VD-PI-RES-04",
    "VD-PI-RES-05",
]


class ResolveParams(FamilyParams):
    issue: ResolveIssue = "VD-PI-RES-01"


class ResolveFamily:
    name: str = "vendor_discovery.resolve"
    version: str = "1"
    specialist: SpecialistId = VD_SPECIALIST
    params_model: type[FamilyParams] = ResolveParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = ResolveParams.model_validate(params.model_dump())
        base_name = names.company_name(seed, "vd", self.name, "legal")
        stated = f"{base_name} DBA Ops" if p.issue == "VD-PI-RES-02" else base_name
        with_id = p.issue in {"VD-PI-RES-01", "VD-PI-RES-02", "VD-PI-RES-05"}
        ftype = (
            "match_candidates" if p.issue in {"VD-PI-RES-03", "VD-PI-RES-04"} else "entity_resolved"
        )
        return build_vd_resolve_case(
            self,
            seed,
            p,
            case_prefix="vd_res",
            planted_issue_id=p.issue,
            stated_name=stated,
            finding_type=ftype,  # type: ignore[arg-type]
            with_identifier=with_id,
        )


FAMILY = ResolveFamily()
register_family(FAMILY)
