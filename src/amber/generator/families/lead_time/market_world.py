"""Synthetic market duration distributions and biased observations per equipment class."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

from amber.generator.seed import rng

__all__ = ["CLASS_BASELINES_DAYS", "MarketWorld", "sample_market_world"]

CLASS_BASELINES_DAYS: dict[str, tuple[int, int]] = {
    "generator_diesel": (210, 48),
    "ups_static": (126, 28),
    "switchgear_lv": (140, 32),
    "switchgear_mv": (238, 56),
    "switchboard": (112, 24),
    "ats": (98, 21),
    "chiller": (182, 42),
    "crah": (154, 35),
    "transformer_dry": (168, 38),
}


@dataclass(frozen=True)
class MarketWorld:
    equipment_class: str
    distribution: Literal["lognormal", "shifted_gamma"]
    true_median_days: int
    true_p80_days: int
    realized_days: int
    marketing_days: int
    analyst_days: int
    baseline_b0_days: int
    market_event: bool


def sample_market_world(seed: int, equipment_class: str, *, thin: bool = False) -> MarketWorld:
    """Sample deterministic latent distribution parameters and biased source realizations."""
    r = rng(seed, "lead_time", "market_world", equipment_class)
    base_med, base_spread = CLASS_BASELINES_DAYS.get(equipment_class, (140, 35))
    dist: Literal["lognormal", "shifted_gamma"] = r.choice(["lognormal", "shifted_gamma"])
    shift = r.randint(-21, 35)
    med = max(42, base_med + shift)
    if dist == "lognormal":
        sigma = 0.24 if thin else 0.18
        mu = math.log(med)
        realized = max(21, round(math.exp(mu + r.gauss(0.0, sigma))))
        p80 = max(med + 7, round(math.exp(mu + 0.841621 * sigma)))
    else:
        shape = 5.0 if thin else 8.0
        scale = base_spread / math.sqrt(shape)
        anchor = max(14.0, med - shape * scale)
        realized = max(21, round(anchor + r.gammavariate(shape, scale)))
        p80 = max(med + 7, round(med + 0.85 * base_spread))

    marketing_bias = r.uniform(0.70, 0.85)  # -15% to -30% optimistic bias
    marketing_days = max(14, round(realized * marketing_bias))
    analyst_days = max(21, round(med * r.uniform(0.95, 1.08)))
    return MarketWorld(
        equipment_class=equipment_class,
        distribution=dist,
        true_median_days=med,
        true_p80_days=p80,
        realized_days=realized,
        marketing_days=marketing_days,
        analyst_days=analyst_days,
        baseline_b0_days=base_med,
        market_event=(seed % 11 == 3),
    )
