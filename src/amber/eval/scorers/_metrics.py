"""Shared MetricResult and statistical helpers for Track C scorers (DOC3 §3.11)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from statistics import fmean

from pydantic import Field

from amber.core.contract.base import StrictModel
from amber.eval.stats import RateCI, cluster_bootstrap_ci, wilson_ci

__all__ = ["MetricResult", "bootstrap_value_metric", "wilson_rate_metric"]


class MetricResult(StrictModel):
    """Typed suite metric output with Wilson CI or case-clustered bootstrap interval."""

    name: str
    value: float
    ci_low: float
    ci_high: float
    n: int
    k: int | None = None
    rate_ci: RateCI | None = None
    details: dict[str, float | int | str] = Field(default_factory=dict[str, float | int | str])


def wilson_rate_metric(
    name: str,
    k: int,
    n: int,
    *,
    zero_rule_of_three: bool = False,
    details: Mapping[str, float | int | str] | None = None,
) -> MetricResult:
    """Wrap binomial counts into a `MetricResult` with Wilson 95% CI."""
    ci = wilson_ci(k, n, zero_rule_of_three=zero_rule_of_three)
    return MetricResult(
        name=name,
        value=ci.rate,
        ci_low=ci.ci_low,
        ci_high=ci.ci_high,
        n=ci.n,
        k=ci.k,
        rate_ci=ci,
        details=dict(details or {}),
    )


def bootstrap_value_metric(
    name: str,
    values_by_case: Mapping[str, Sequence[float]],
    *,
    seed: int = 17,
    resamples: int = 1000,
    details: Mapping[str, float | int | str] | None = None,
) -> MetricResult:
    """Wrap continuous per-case metric values into a `MetricResult` with cluster bootstrap CI."""
    non_empty = {cid: vals for cid, vals in values_by_case.items() if vals}
    if not non_empty:
        return MetricResult(
            name=name, value=0.0, ci_low=0.0, ci_high=0.0, n=0, details=dict(details or {})
        )
    point, lo, hi = cluster_bootstrap_ci(non_empty, resamples=resamples, seed=seed, stat=fmean)
    return MetricResult(
        name=name,
        value=point,
        ci_low=lo,
        ci_high=hi,
        n=sum(len(v) for v in non_empty.values()),
        details=dict(details or {}),
    )
