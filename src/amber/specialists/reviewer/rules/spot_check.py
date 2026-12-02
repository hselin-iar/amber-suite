"""RC-8: spot-check selection (§P.3.4) — pure; the rate comes from the rule pack."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

from amber.core.contract.tasks.reviewer import SampleRule
from amber.specialists.reviewer.domain.sampling import spot_check_pick

__all__ = ["pick"]


def pick(
    candidates: Sequence[str],
    *,
    rate: Decimal,
    seed: str,
    large: bool,
    min_one_large: bool,
    tr8: bool,
    challenged: bool,
) -> tuple[list[str], SampleRule | None]:
    """RC-8a: a Large package with no challenge on its triggered targets; RC-8b: TR-8 asked."""
    if tr8:
        return spot_check_pick(candidates, rate, seed, min_one=True), "RC-8b"
    if large and not challenged:
        return spot_check_pick(candidates, rate, seed, min_one=min_one_large), "RC-8a"
    return [], None
