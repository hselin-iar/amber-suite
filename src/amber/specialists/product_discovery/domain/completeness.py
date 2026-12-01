"""Compute evidence completeness and deterministic shortlist order."""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from amber.core.contract.tasks.product_discovery import ListedAs

from .cells import CellResult, Requirement


@dataclass(frozen=True)
class Completeness:
    product_id: str
    required_total: int
    required_evidenced: int
    unknown_count: int
    conflict_count: int
    completeness_pct: Decimal
    listed_as: ListedAs

    @property
    def sort_key(self) -> str:
        return f"{self.completeness_pct / 100:.3f}|{self.unknown_count}|{self.conflict_count}"


def compute(
    product_id: str,
    cells: Sequence[tuple[Requirement, CellResult]],
    *,
    minimum_pct: Decimal | None,
) -> Completeness:
    required = [
        (req, cell)
        for req, cell in cells
        if req.requirement_class == "REQUIRED" and cell.status != "NOT_APPLICABLE"
    ]
    decisive = {"MET_BY_EVIDENCE", "NOT_MET", "NEAR_MISS"}
    evidenced = sum(cell.status in decisive for _, cell in required)
    unknown = sum(cell.status in {"UNKNOWN", "CLAIMED_ONLY"} for _, cell in required)
    conflicts = sum(cell.status in {"CONFLICT_VALUE", "CONFLICT_CONDITION"} for _, cell in required)
    percent = (Decimal(100 * evidenced) / len(required) if required else Decimal(100)).quantize(
        Decimal(".001")
    )
    must_match_gap = any(req.must_match and cell.status not in decisive for req, cell in required)
    listed: ListedAs = "INSUFFICIENT_EVIDENCE"
    if required and minimum_pct is not None and percent >= minimum_pct and not must_match_gap:
        listed = "SHORTLIST_FOR_REVIEW"
    return Completeness(product_id, len(required), evidenced, unknown, conflicts, percent, listed)


def rank(items: Sequence[Completeness]) -> list[int]:
    ordered = sorted(
        range(len(items)),
        key=lambda index: (
            -items[index].completeness_pct,
            items[index].unknown_count,
            items[index].conflict_count,
            items[index].product_id,
        ),
    )
    positions = [0] * len(ordered)
    for position, index in enumerate(ordered, 1):
        positions[index] = position
    return positions
