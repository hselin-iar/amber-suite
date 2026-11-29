"""Derive expiry dates without converting missing dates into failures."""

from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from itertools import chain

from amber.core.contract.tasks.prequal import Milestone


def compute_valid_until(
    met_evidence_expiries: Iterable[date],
    snapshot_expiries: Iterable[date],
) -> date | None:
    return min(chain(met_evidence_expiries, snapshot_expiries), default=None)


def expiries_before_milestones(
    expiries: Mapping[str, date],
    milestones: Sequence[Milestone],
) -> list[tuple[str, date, Milestone]]:
    ordered = sorted(milestones, key=lambda milestone: milestone.date)
    result: list[tuple[str, date, Milestone]] = []
    for criterion, expiry in sorted(expiries.items()):
        following = next((milestone for milestone in ordered if expiry < milestone.date), None)
        if following is not None:
            result.append((criterion, expiry, following))
    return result
