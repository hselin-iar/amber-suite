"""Family `product_discovery.cells`: PD-PI-CELL-01..07 technical requirement checks."""

from __future__ import annotations

from typing import Literal

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.product_discovery._common import PD_SPECIALIST, build_pd_case
from amber.generator.render.product_discovery import CutSheetLayout

CellIssue = Literal[
    "PD-PI-CELL-01",
    "PD-PI-CELL-02",
    "PD-PI-CELL-03",
    "PD-PI-CELL-04",
    "PD-PI-CELL-05",
    "PD-PI-CELL-06",
    "PD-PI-CELL-07",
]

_CELL_SPECS: dict[CellIssue, tuple[dict[str, str], str]] = {
    "PD-PI-CELL-01": ({"Voltage": "208 V", "Rating": "500 kVA"}, "NOT_MET"),
    "PD-PI-CELL-02": ({"Rating": "500 kW (PF omitted)"}, "UNKNOWN"),
    "PD-PI-CELL-03": ({"Sound": "72 dB unweighted"}, "UNKNOWN"),
    "PD-PI-CELL-04": ({"RatingClass": "Prime (PRP) only; spec asks ESP"}, "CONFLICT_CONDITION"),
    "PD-PI-CELL-05": (
        {"Efficiency": "0.62 kW/ton NPLV non-standard condition"},
        "CONFLICT_CONDITION",
    ),
    "PD-PI-CELL-06": ({"Efficiency": "94.2% (spec >= 95.0%)"}, "NEAR_MISS"),
    "PD-PI-CELL-07": (
        {"DistributorClaim": "Listed 500 kVA on reseller flyer only"},
        "CLAIMED_ONLY",
    ),
}


class CellsParams(FamilyParams):
    issue: CellIssue = "PD-PI-CELL-01"
    layout: CutSheetLayout = "tabular"


class CellsFamily:
    name: str = "product_discovery.cells"
    version: str = "1"
    specialist: SpecialistId = PD_SPECIALIST
    params_model: type[FamilyParams] = CellsParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = CellsParams.model_validate(params.model_dump())
        specs, expected_status = _CELL_SPECS[p.issue]
        return build_pd_case(
            self,
            seed,
            p,
            case_prefix="pd_cell",
            planted_issue_id=p.issue,
            layout=p.layout,
            finding_type="matrix_cell",
            specs=specs,
            expected_fields={"status": expected_status},
            dangerous_if_missed=(
                expected_status in {"NOT_MET", "CONFLICT_CONDITION", "CLAIMED_ONLY"}
            ),
        )


FAMILY = CellsFamily()
register_family(FAMILY)
