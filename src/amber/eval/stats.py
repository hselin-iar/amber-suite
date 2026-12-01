"""Eval statistics: Wilson rates, clustered bootstrap, pass^k (DOC3-overall §3.11).

`wilson_interval`, `paired_cluster_delta` and `seed_from` are re-exported from
`amber.core.domain.stats` (DOC3-private_deployment A-DP-5).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from statistics import fmean

import numpy as np

from amber.core.contract.base import StrictModel
from amber.core.domain.stats import paired_cluster_delta, seed_from, wilson_interval

__all__ = [
    "AbstentionStats",
    "RateCI",
    "cluster_bootstrap_ci",
    "jaccard_set",
    "paired_cluster_delta",
    "pass_hat_k",
    "seed_from",
    "wilson_ci",
    "wilson_interval",
]

_Z_95 = 1.959963984540054


class RateCI(StrictModel):
    k: int
    n: int
    rate: float
    ci_low: float
    ci_high: float


class AbstentionStats(StrictModel):
    abstain_precision: float
    abstain_recall: float
    answer_rate: float
    aurc: float
    n_unanswerable: int
    n_answerable: int


def wilson_ci(
    k: int,
    n: int,
    *,
    zero_rule_of_three: bool = False,
    z: float = _Z_95,
) -> RateCI:
    """Wilson 95% binomial CI; with `zero_rule_of_three`, k == 0 gives [0, min(1, 3/n)]."""
    lo, hi = wilson_interval(k, n, z)
    if n == 0:
        return RateCI(k=0, n=0, rate=0.0, ci_low=0.0, ci_high=0.0)
    if k == 0 and zero_rule_of_three:
        lo, hi = 0.0, min(1.0, 3.0 / n)
    return RateCI(k=k, n=n, rate=k / n, ci_low=lo, ci_high=hi)


def jaccard_set(actual: set[str], expected: set[str]) -> float:
    """Exact set Jaccard index (1.0 when both sets are empty)."""
    union = actual | expected
    if not union:
        return 1.0
    return len(actual & expected) / len(union)


def cluster_bootstrap_ci(
    values_by_case: Mapping[str, Sequence[float]],
    resamples: int,
    seed: int,
    stat: Callable[[Sequence[float]], float] = fmean,
) -> tuple[float, float, float]:
    """(point, 2.5th, 97.5th percentile) of `stat` over pooled values, resampling whole cases."""
    if not values_by_case:
        raise ValueError("no cases to bootstrap")
    if resamples < 1:
        raise ValueError(f"resamples must be >= 1, got {resamples}")
    clusters = [list(values_by_case[case_id]) for case_id in sorted(values_by_case)]
    empty = [case_id for case_id, values in values_by_case.items() if not values]
    if empty:
        raise ValueError(f"cases with no values: {sorted(empty)}")
    n = len(clusters)
    rng = np.random.default_rng(seed)
    rows: list[list[int]] = rng.integers(0, n, size=(resamples, n)).tolist()
    samples = [stat([v for i in row for v in clusters[i]]) for row in rows]
    lo, hi = np.percentile(samples, [2.5, 97.5]).tolist()
    return (stat([v for values in clusters for v in values]), lo, hi)


def pass_hat_k(correct_by_case: Mapping[str, Sequence[bool]], k: int = 3) -> RateCI:
    """Share of cases whose first k runs are all correct (DOC2 pass^3), with a Wilson CI."""
    if k < 1:
        raise ValueError(f"k must be >= 1, got {k}")
    short = sorted(case_id for case_id, runs in correct_by_case.items() if len(runs) < k)
    if short:
        raise ValueError(f"cases with fewer than {k} runs: {short}")
    passed = sum(1 for runs in correct_by_case.values() if all(runs[:k]))
    return wilson_ci(passed, len(correct_by_case))
