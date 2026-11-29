"""Use evidenced comparison cells to construct lead-time rating mirrors."""

from decimal import Decimal

from amber.core.contract.tasks.product_discovery import PdHo2Rating

from .cells import CellResult


def to_lead_time_rating(cell: CellResult, unit: str) -> PdHo2Rating | None:
    if cell.status not in {"MET_BY_EVIDENCE", "NOT_MET", "NEAR_MISS"}:
        return None
    if not isinstance(cell.offered_value, Decimal) or cell.offered_value <= 0:
        return None
    target = {"kV.A": "kVA", "MV.A": "MVA"}.get(unit, unit)
    if target not in {"kW", "MW", "A", "kVA", "MVA", "ton_refrigeration"}:
        return None
    return PdHo2Rating.model_validate({"value": cell.offered_value, "unit": target})
