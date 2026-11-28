"""Combine comparable source distributions without external services."""

from collections.abc import Sequence
from decimal import Decimal
from math import floor, fsum

from amber.core.contract.tasks.lead_time import PoolMethod, Quantiles
from amber.specialists.lead_time.domain.components import Component
from amber.specialists.lead_time.domain.units import round_days
from amber.specialists.lead_time.models import PoolResult

PS = (0.10, 0.50, 0.80, 0.90)


class NoComponents(ValueError):
    """There are no components with positive weight."""


def _positive(components: Sequence[Component]) -> tuple[list[Component], float]:
    active = [component for component in components if component.weight > 0]
    if not active:
        raise NoComponents("The pool has no positive-weight distributions")
    return active, fsum(component.weight for component in active)


def linear_pool(
    components: Sequence[Component],
    ps: Sequence[float] = PS,
    tol_days: float = 0.01,
    max_iter: int = 200,
) -> dict[float, float]:
    if tol_days <= 0 or max_iter < 1:
        raise ValueError("Pool precision and iteration limit must be positive")
    active, total = _positive(components)
    lower = min(component.support[0] for component in active)
    upper = max(component.support[1] for component in active)

    def cdf(day: float) -> float:
        return fsum(component.weight * component.cdf(day) for component in active) / total

    result: dict[float, float] = {}
    for p in ps:
        if not 0 <= p <= 1:
            raise ValueError("Probability must be between zero and one")
        left, right = lower, upper
        if p <= cdf(lower):
            result[p] = lower
            continue
        for _ in range(max_iter):
            if right - left <= tol_days:
                break
            middle = (left + right) / 2
            if cdf(middle) >= p:
                right = middle
            else:
                left = middle
        # Check an integer boundary inside the bracket before applying ceiling rounding.
        boundary = floor(right)
        result[p] = float(boundary) if left <= boundary and cdf(boundary) >= p else right
    return result


def quantile_average(
    components: Sequence[Component],
    ps: Sequence[float] = PS,
) -> dict[float, float]:
    active, total = _positive(components)
    return {
        p: fsum(component.weight * component.quantile(p) for component in active) / total
        for p in ps
    }


def _rounded(values: dict[float, float]) -> Quantiles:
    return Quantiles(
        p10=round_days(Decimal(str(values[0.1])), kind="p10"),
        p50=round_days(Decimal(str(values[0.5])), kind="p50"),
        p80=round_days(Decimal(str(values[0.8])), kind="p80"),
        p90=round_days(Decimal(str(values[0.9])), kind="p90"),
    )


def pool_both(components: Sequence[Component], released: PoolMethod) -> PoolResult:
    active, total = _positive(components)
    return PoolResult(
        _rounded(linear_pool(active)),
        _rounded(quantile_average(active)),
        released,
        len(active),
        total,
    )
