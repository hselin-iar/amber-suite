"""Source ranges and expert distributions."""

from dataclasses import dataclass
from itertools import pairwise
from math import isfinite
from typing import Protocol


class Component(Protocol):
    @property
    def weight(self) -> float: ...
    def cdf(self, x: float) -> float: ...
    def quantile(self, p: float) -> float: ...
    @property
    def support(self) -> tuple[float, float]: ...


@dataclass(frozen=True)
class UniformComponent:
    low: float
    high: float
    weight: float

    def __post_init__(self) -> None:
        if not (isfinite(self.low) and isfinite(self.high) and self.low <= self.high):
            raise ValueError("Uniform bounds must be finite and ordered")
        if not isfinite(self.weight) or self.weight < 0:
            raise ValueError("Component weight must be nonnegative and finite")

    @property
    def support(self) -> tuple[float, float]:
        return self.low, self.high

    def cdf(self, x: float) -> float:
        if x < self.low:
            return 0.0
        if x >= self.high:
            return 1.0
        return (x - self.low) / (self.high - self.low)

    def quantile(self, p: float) -> float:
        if not 0 <= p <= 1:
            raise ValueError("Probability must be between zero and one")
        return self.low + p * (self.high - self.low)


@dataclass(frozen=True)
class PiecewiseUniformComponent:
    p10: float
    p50: float
    p90: float
    t: float
    weight: float

    def __post_init__(self) -> None:
        if not all(isfinite(v) for v in (self.p10, self.p50, self.p90, self.t, self.weight)):
            raise ValueError("Expert quantiles, tail and weight must be finite")
        if not self.p10 < self.p50 < self.p90 or self.t < 0 or self.weight < 0:
            raise ValueError(
                "Expert quantiles must increase and tail and weight must be nonnegative"
            )

    @property
    def support(self) -> tuple[float, float]:
        return self.p10 - self.t * (self.p50 - self.p10), self.p90 + self.t * (self.p90 - self.p50)

    def cdf(self, x: float) -> float:
        low, high = self.support
        levels = (low, self.p10, self.p50, self.p90, high)
        masses = (0.1, 0.4, 0.4, 0.1)
        return sum(
            mass * UniformComponent(a, b, mass).cdf(x)
            for (a, b), mass in zip(pairwise(levels), masses, strict=True)
        )

    def quantile(self, p: float) -> float:
        if not 0 <= p <= 1:
            raise ValueError("Probability must be between zero and one")
        low, high = self.support
        limits = (low, self.p10, self.p50, self.p90, high)
        probabilities = (0.0, 0.1, 0.5, 0.9, 1.0)
        for (a, b), (left, right) in zip(pairwise(limits), pairwise(probabilities), strict=True):
            if p <= right:
                return a + (b - a) * (p - left) / (right - left)
        return high


def row_component(
    low_days: float, high_days: float, weight: float, coverage: float
) -> UniformComponent:
    if not 0 < coverage <= 1:
        raise ValueError("Range coverage must be greater than zero and at most one")
    extra = (high_days - low_days) * (1 - coverage) / (2 * coverage)
    return UniformComponent(low_days - extra, high_days + extra, weight)


def point_value_range(v: float, h: float) -> tuple[float, float]:
    return v * (1 - h), v * (1 + h)


def open_ended_range(low: float, factor: float) -> tuple[float, float]:
    return low, low * factor
