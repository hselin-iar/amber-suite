"""Two-quantile lognormal fit and P10 derivation via scipy.stats.norm.ppf."""

from __future__ import annotations

import math
from typing import Any, cast

from scipy.stats import norm  # pyright: ignore[reportMissingTypeStubs]

__all__ = ["derive_p10", "fit_two_quantile", "p10_within_tolerance"]


def fit_two_quantile(p50: float, p80: float) -> tuple[float, float]:
    """Fit lognormal (mu, sigma) from positive strictly ordered quantiles (P50, P80)."""
    if p50 <= 0.0:
        raise ValueError(f"p50 must be positive, got {p50}")
    if p80 <= p50:
        raise ValueError(f"p80 ({p80}) must exceed p50 ({p50}) to fit lognormal spread")
    z80 = float(cast(Any, norm).ppf(0.8))
    mu = math.log(p50)
    sigma = (math.log(p80) - mu) / z80
    return mu, sigma


def derive_p10(p50: float, p80: float) -> float:
    """Derive P10 = exp(mu - z90 * sigma) with z90 = norm.ppf(0.9)."""
    mu, sigma = fit_two_quantile(p50, p80)
    z90 = float(cast(Any, norm).ppf(0.9))
    return math.exp(mu - z90 * sigma)


def p10_within_tolerance(
    derived_p10: float,
    supplied_p10: float,
    tol: float = 0.10,
) -> bool:
    """Check derived P10 against supplied P10 within relative tolerance (default ±10%)."""
    if supplied_p10 <= 0.0:
        return False
    return abs(derived_p10 - supplied_p10) / supplied_p10 <= tol
