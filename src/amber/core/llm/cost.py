"""Token -> cost estimate per model (DOC3-overall §3.7); the figure goes into `llm.call`."""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal

from amber.core.llm.models import CostRow

__all__ = ["CostTable"]

_MILLION = Decimal(1_000_000)


class CostTable:
    """Rates from `config/models.yaml` `costs:`. A model without a row has no estimate (None)."""

    def __init__(self, rows: Iterable[CostRow]) -> None:
        self._rows = {row.model_id: row for row in rows}

    def estimate(self, model_id: str, tokens_in: int, tokens_out: int) -> Decimal | None:
        row = self._rows.get(model_id)
        if row is None:
            return None
        cost = (tokens_in * row.input_per_mtok + tokens_out * row.output_per_mtok) / _MILLION
        return cost.normalize() if cost else Decimal(0)
