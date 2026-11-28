"""Select reference rows by stated evidence period."""

from calendar import monthrange
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal

from amber.core.contract.tasks.lead_time import EvidenceRowRecord


@dataclass(frozen=True)
class WindowResult:
    included: tuple[str, ...]
    excluded: tuple[tuple[str, Literal["out_of_window"]], ...]
    extended: bool


def _subtract_months(today: date, months: int) -> date:
    year, zero_month = divmod(today.year * 12 + today.month - 1 - months, 12)
    month = zero_month + 1
    return date(year, month, min(today.day, monthrange(year, month)[1]))


def select_window(
    rows: Sequence[EvidenceRowRecord],
    today: date,
    w_months: int,
    w2_months: int,
) -> WindowResult:
    if not 0 < w_months <= w2_months:
        raise ValueError("Evidence windows must be positive and ordered")
    cutoff = _subtract_months(today, w_months)
    extended = (
        bool(rows)
        and w2_months > w_months
        and not any(row.rank in {"R1", "R2", "R3", "M"} and row.as_of_end >= cutoff for row in rows)
    )
    if extended:
        cutoff = _subtract_months(today, w2_months)

    included: list[str] = []
    excluded: list[tuple[str, Literal["out_of_window"]]] = []
    for row in rows:
        if row.as_of_end >= cutoff:
            included.append(row.row_id)
        else:
            excluded.append((row.row_id, "out_of_window"))
    return WindowResult(tuple(included), tuple(excluded), extended)
