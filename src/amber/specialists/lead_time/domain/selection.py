"""Compare pool methods on paired development cases before evaluation is sealed."""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from math import ceil, isfinite
from random import Random
from statistics import fmean
from typing import Literal

from amber.core.contract.tasks.lead_time import PoolMethod

type Family = Literal["electrical", "mechanical"]


@dataclass(frozen=True)
class Forecast:
    p10: float
    p80: float
    p90: float

    def __post_init__(self) -> None:
        if not all(isfinite(v) for v in (self.p10, self.p80, self.p90)):
            raise ValueError("Forecasts require finite quantiles")
        if not self.p10 <= self.p80 <= self.p90:
            raise ValueError("Forecast quantiles must be ordered")


@dataclass(frozen=True)
class DevCaseResult:
    case_id: str
    family: Family
    observed_days: float
    long_lead: bool
    linear_pool: Forecast
    quantile_average: Forecast


@dataclass(frozen=True)
class SelectionCfg:
    alpha: float
    min_p80_coverage: float
    max_long_lead_regression: float
    min_family_cases: int
    bootstrap_samples: int
    confidence: float

    def __post_init__(self) -> None:
        if not 0 < self.alpha < 1 or not 0 < self.confidence < 1:
            raise ValueError("Alpha and confidence must be between zero and one")
        if not 0 <= self.min_p80_coverage <= 1 or not 0 <= self.max_long_lead_regression <= 1:
            raise ValueError("Coverage and regression tolerance must be proportions")
        if self.min_family_cases < 1 or self.bootstrap_samples < 1:
            raise ValueError("Case and bootstrap counts must be positive")


@dataclass(frozen=True)
class PoolMethodDecision:
    default: PoolMethod
    method_by_family: dict[Family, PoolMethod]


def interval_score(lower: float, upper: float, observed: float, alpha: float = 0.2) -> float:
    if not all(isfinite(v) for v in (lower, upper, observed)) or lower > upper:
        raise ValueError("Interval bounds must be finite and ordered")
    if not 0 < alpha < 1:
        raise ValueError("Alpha must be between zero and one")
    return (upper - lower) + (2 / alpha) * max(lower - observed, observed - upper, 0)


def pinball(q: float, y: float, tau: float) -> float:
    if not isfinite(q) or not isfinite(y) or not 0 < tau < 1:
        raise ValueError("Pinball requires finite values and a quantile in (0, 1)")
    return max(tau * (y - q), (tau - 1) * (y - q))


def _select(cases: Sequence[DevCaseResult], cfg: SelectionCfg, rng: Random) -> PoolMethod:
    fallback: PoolMethod = "linear_pool"
    if not cases:
        return fallback
    coverage = fmean(case.observed_days <= case.quantile_average.p80 for case in cases)
    if coverage < cfg.min_p80_coverage:
        return fallback
    long_lead = [case for case in cases if case.long_lead]
    if long_lead:
        missed_lp = fmean(case.observed_days > case.linear_pool.p80 for case in long_lead)
        missed_qa = fmean(case.observed_days > case.quantile_average.p80 for case in long_lead)
        if missed_qa - missed_lp > cfg.max_long_lead_regression:
            return fallback

    clusters: dict[str, list[float]] = defaultdict(list)
    for case in cases:
        lp, qa, observed = case.linear_pool, case.quantile_average, case.observed_days
        delta = interval_score(qa.p10, qa.p90, observed, cfg.alpha) - interval_score(
            lp.p10, lp.p90, observed, cfg.alpha
        )
        clusters[case.case_id].append(delta)
    if len(clusters) < 2 or fmean(delta for cluster in clusters.values() for delta in cluster) >= 0:
        return fallback
    totals = [(sum(clusters[key]), len(clusters[key])) for key in sorted(clusters)]
    samples: list[float] = []
    for _ in range(cfg.bootstrap_samples):
        draw = rng.choices(totals, k=len(totals))
        samples.append(sum(total for total, _ in draw) / sum(count for _, count in draw))
    samples.sort()
    upper = ceil((1 + cfg.confidence) * cfg.bootstrap_samples / 2) - 1
    return "quantile_average" if samples[upper] < 0 else fallback


def select_pool_method(
    cases: Sequence[DevCaseResult],
    cfg: SelectionCfg,
    seed: int,
) -> PoolMethodDecision:
    rng = Random(seed)
    families: tuple[Family, ...] = ("electrical", "mechanical")
    subsets: dict[Family, list[DevCaseResult]] = {
        family: [case for case in cases if case.family == family] for family in families
    }
    default = _select(cases, cfg, rng)
    methods: dict[Family, PoolMethod] = {}
    if all(
        len({case.case_id for case in subset}) >= cfg.min_family_cases
        for subset in subsets.values()
    ):
        for family, subset in subsets.items():
            methods[family] = _select(subset, cfg, rng)
    return PoolMethodDecision(default, methods)
