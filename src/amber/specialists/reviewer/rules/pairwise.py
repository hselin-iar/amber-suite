"""RC-11: both orders; a flip releases no verdict (§P.3.4, E21, E22) — pure."""

from __future__ import annotations

from collections.abc import Sequence

from amber.core.contract.tasks.reviewer import Verdict

__all__ = ["apply_orders"]


def apply_orders(ab: Sequence[Verdict], ba: Sequence[Verdict]) -> tuple[bool, Verdict | None]:
    """(flip, released verdict). Any difference across all trials of both orders is a flip."""
    if not ab or not ba:
        raise ValueError("pairwise needs at least one trial per order")
    seen = set(ab) | set(ba)
    if len(seen) > 1:
        return True, None
    return False, next(iter(seen))
