"""Owner-estimate class bands helper (`bands.py`, DOC3 §P.3.3)."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal

from amber.core.contract.tasks.bid_leveling import OwnerEstimateClass

__all__ = ["estimate_band"]


def estimate_band(
    est_class: OwnerEstimateClass,
    plug_bands: Mapping[str, tuple[Decimal, Decimal]],
) -> tuple[Decimal, Decimal]:
    """Return configured percentage range for an ASTM/AACE estimate class (`unknown` -> class_3)."""
    return plug_bands.get(est_class, plug_bands["unknown"])
