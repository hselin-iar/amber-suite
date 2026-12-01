from __future__ import annotations

from collections.abc import Sequence

import pytest
from pydantic import ValidationError

from amber.core.domain import stats as domain_stats
from amber.eval import stats
from amber.eval.stats import (
    AbstentionStats,
    RateCI,
    cluster_bootstrap_ci,
    jaccard_set,
    pass_hat_k,
    wilson_ci,
)


def test_reexports_domain_helpers() -> None:
    assert stats.wilson_interval is domain_stats.wilson_interval
    assert stats.paired_cluster_delta is domain_stats.paired_cluster_delta
    assert stats.seed_from is domain_stats.seed_from


def test_wilson_ci_reference_values() -> None:
    ci = wilson_ci(81, 263)
    assert (ci.k, ci.n) == (81, 263)
    assert ci.rate == pytest.approx(81 / 263)
    assert round(ci.ci_low, 4) == 0.2553
    assert round(ci.ci_high, 4) == 0.3662


def test_wilson_ci_zero_rule_of_three() -> None:
    plain = wilson_ci(0, 10)
    assert (plain.ci_low, round(plain.ci_high, 4)) == (0.0, 0.2775)
    ruled = wilson_ci(0, 10, zero_rule_of_three=True)
    assert (ruled.rate, ruled.ci_low, ruled.ci_high) == (0.0, 0.0, pytest.approx(0.3))
    assert wilson_ci(0, 2, zero_rule_of_three=True).ci_high == 1.0


def test_wilson_ci_rule_of_three_only_at_zero() -> None:
    assert wilson_ci(5, 10, zero_rule_of_three=True) == wilson_ci(5, 10)


def test_wilson_ci_empty_and_invalid() -> None:
    assert wilson_ci(0, 0) == RateCI(k=0, n=0, rate=0.0, ci_low=0.0, ci_high=0.0)
    with pytest.raises(ValueError, match="invalid binomial counts"):
        wilson_ci(3, 2)


def test_models_are_strict() -> None:
    with pytest.raises(ValidationError):
        RateCI.model_validate({"k": 1, "n": 2, "rate": 0.5, "ci_low": 0.1, "ci_high": 0.9, "x": 1})
    AbstentionStats(
        abstain_precision=1.0,
        abstain_recall=0.5,
        answer_rate=0.8,
        aurc=0.1,
        n_unanswerable=2,
        n_answerable=8,
    )


def test_jaccard_set() -> None:
    assert jaccard_set(set(), set()) == 1.0
    assert jaccard_set({"a", "b"}, {"b", "c"}) == pytest.approx(1 / 3)
    assert jaccard_set({"a"}, set()) == 0.0


VALUES = {
    "C-03": [1.0, 1.0, 0.0],
    "C-01": [0.0, 0.0, 0.0],
    "C-02": [1.0, 1.0, 1.0],
    "C-05": [1.0, 0.0, 1.0],
    "C-04": [0.0, 1.0, 1.0],
}


def test_cluster_bootstrap_point_and_bounds() -> None:
    point, lo, hi = cluster_bootstrap_ci(VALUES, resamples=500, seed=5)
    assert point == pytest.approx(9 / 15)
    assert 0.0 <= lo <= point <= hi <= 1.0


SCORES = {f"C-{i:02d}": [0.1 * i + 0.013 * j for j in range(3)] for i in range(8)}


def test_cluster_bootstrap_deterministic_by_seed() -> None:
    first = cluster_bootstrap_ci(SCORES, resamples=400, seed=9)
    assert cluster_bootstrap_ci(SCORES, resamples=400, seed=9) == first
    assert cluster_bootstrap_ci(SCORES, resamples=400, seed=10) != first


def test_cluster_bootstrap_ignores_dict_order() -> None:
    reordered = dict(reversed(list(VALUES.items())))
    assert cluster_bootstrap_ci(reordered, resamples=400, seed=9) == cluster_bootstrap_ci(
        VALUES, resamples=400, seed=9
    )


def test_cluster_bootstrap_resamples_cases_not_repeats() -> None:
    # Each case is internally constant, so resampling whole cases yields only pooled means
    # that are multiples of 1/2 for two cases; resampling single repeats would not.
    point, lo, hi = cluster_bootstrap_ci({"A": [1.0] * 4, "B": [0.0] * 4}, resamples=300, seed=2)
    assert point == 0.5
    assert {lo, hi} <= {0.0, 0.5, 1.0}


def test_cluster_bootstrap_custom_stat() -> None:
    def share_of_ones(xs: Sequence[float]) -> float:
        return sum(1 for x in xs if x == 1.0) / len(xs)

    point, _, _ = cluster_bootstrap_ci(VALUES, resamples=50, seed=1, stat=share_of_ones)
    assert point == pytest.approx(9 / 15)


def test_cluster_bootstrap_rejects_empty() -> None:
    with pytest.raises(ValueError, match="no cases"):
        cluster_bootstrap_ci({}, resamples=10, seed=0)
    with pytest.raises(ValueError, match="no values"):
        cluster_bootstrap_ci({"A": [1.0], "B": []}, resamples=10, seed=0)
    with pytest.raises(ValueError, match="resamples"):
        cluster_bootstrap_ci(VALUES, resamples=0, seed=0)


def test_pass_hat_3_requires_every_run() -> None:
    ci = pass_hat_k(
        {
            "C-1": [True, True, True],
            "C-2": [True, False, True],
            "C-3": [True, True, True],
            "C-4": [False, False, False],
        }
    )
    assert (ci.k, ci.n, ci.rate) == (2, 4, 0.5)
    assert ci == wilson_ci(2, 4)


def test_pass_hat_k_custom_k_and_empty() -> None:
    assert pass_hat_k({"A": [True], "B": [False]}, k=1).k == 1
    assert pass_hat_k({}) == wilson_ci(0, 0)


def test_pass_hat_k_uses_first_k_runs() -> None:
    assert pass_hat_k({"A": [True, True, True, False]}).k == 1


def test_pass_hat_k_rejects_short_cases_and_bad_k() -> None:
    with pytest.raises(ValueError, match="fewer than 3 runs"):
        pass_hat_k({"A": [True, True, True], "B": [True, True]})
    with pytest.raises(ValueError, match="k must be"):
        pass_hat_k({"A": [True]}, k=0)
