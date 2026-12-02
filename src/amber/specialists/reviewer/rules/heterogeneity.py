"""RC-10: cap the reviewer-derived band by heterogeneity (§P.3.4) — pure."""

from __future__ import annotations

from typing import Literal

from amber.core.contract.tasks.reviewer import Heterogeneity
from amber.specialists.reviewer.domain.heterogeneity import band_cap

__all__ = ["apply"]

Band = Literal["low", "medium", "high"]
_RANK: dict[str, int] = {"low": 0, "medium": 1, "high": 2}


def apply(band: Band, h: Heterogeneity) -> Band:
    cap = band_cap(h)
    return cap if _RANK[band] > _RANK[cap] else band
