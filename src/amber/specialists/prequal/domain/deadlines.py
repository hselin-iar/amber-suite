"""Compute a deadline from the earliest scheduled milestone."""

from collections.abc import Sequence
from datetime import date, timedelta

from amber.core.contract.tasks.prequal import Milestone


def open_item_deadline(
    milestones: Sequence[Milestone],
    as_of: date,
    lead_days: int,
) -> date | None:
    if lead_days < 0:
        raise ValueError("Lead days cannot be negative")
    earliest = min((milestone.date for milestone in milestones), default=None)
    return max(earliest - timedelta(days=lead_days), as_of) if earliest is not None else None
