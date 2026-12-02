"""RC-4 presence check: an equivalence claim must cite both sides (code lane, R-EQ-1) — pure."""

from __future__ import annotations

from amber.core.contract.tasks.reviewer import EquivalenceCause

__all__ = ["check_both_sides"]


def check_both_sides(*, left_cited: bool, right_cited: bool) -> EquivalenceCause | None:
    """`one_side_uncited` when either side has no cited evidence; None when both do."""
    return None if left_cited and right_cited else "one_side_uncited"
