from __future__ import annotations

import hashlib
from collections.abc import Sequence
from statistics import fmean

import numpy as np
import pytest

from amber.core.domain.stats import paired_cluster_delta, seed_from, wilson_interval

# Reference intervals: published examples plus scipy.stats.binomtest(...).proportion_ci(
# method="wilson") computed outside the code under test.
WILSON_95 = [
    (0, 10, 0.0, 0.2775),
    (5, 10, 0.2366, 0.7634),
    (81, 263, 0.2553, 0.3662),
    (1, 1, 0.2065, 1.0),
    (10, 10, 0.7225, 1.0),
    (3, 40, 0.0258, 0.1986),
    (38, 40, 0.8350, 0.9862),
    (0, 1, 0.0, 0.7935),
    (1, 3, 0.0615, 0.7923),
]


@pytest.mark.parametrize(("k", "n", "lo", "hi"), WILSON_95)
def test_wilson_matches_reference(k: int, n: int, lo: float, hi: float) -> None:
    got_lo, got_hi = wilson_interval(k, n)
    assert round(got_lo, 4) == lo
    assert round(got_hi, 4) == hi


def test_wilson_custom_z() -> None:
    lo, hi = wilson_interval(7, 20, z=1.644853626951472)
    assert round(lo, 4) == 0.2023
    assert round(hi, 4) == 0.5335


def test_wilson_empty_sample() -> None:
    assert wilson_interval(0, 0) == (0.0, 0.0)


@pytest.mark.parametrize(("k", "n"), [(-1, 5), (6, 5), (0, -1), (1, 0)])
def test_wilson_invalid_counts(k: int, n: int) -> None:
    with pytest.raises(ValueError, match="invalid binomial counts"):
        wilson_interval(k, n)


def _rate(xs: Sequence[float]) -> float:
    return fmean(xs)


BASE = [0.0, 1.0, 1.0, 0.0, 1.0, 0.0, 1.0, 1.0, 0.0, 1.0]
CAND = [1.0, 1.0, 1.0, 0.0, 1.0, 1.0, 1.0, 1.0, 0.0, 1.0]


def test_delta_is_cand_minus_base() -> None:
    delta, lo, hi = paired_cluster_delta(BASE, CAND, _rate, resamples=500, seed=7)
    assert delta == pytest.approx(0.2)
    assert lo <= delta <= hi


def test_delta_follows_doc_recipe() -> None:
    rng = np.random.default_rng(11)
    rows: list[list[int]] = rng.integers(0, len(BASE), size=(200, len(BASE))).tolist()
    diffs = [_rate([CAND[i] for i in row]) - _rate([BASE[i] for i in row]) for row in rows]
    lo, hi = np.percentile(diffs, [2.5, 97.5])
    assert paired_cluster_delta(BASE, CAND, _rate, resamples=200, seed=11) == (
        pytest.approx(0.2),
        pytest.approx(float(lo)),
        pytest.approx(float(hi)),
    )


def test_delta_is_deterministic_by_seed() -> None:
    first = paired_cluster_delta(BASE, CAND, _rate, resamples=300, seed=42)
    assert paired_cluster_delta(BASE, CAND, _rate, resamples=300, seed=42) == first
    assert paired_cluster_delta(BASE, CAND, _rate, resamples=300, seed=43) != first


def test_identical_runs_keep_pairing() -> None:
    assert paired_cluster_delta(BASE, list(BASE), _rate, resamples=300, seed=1) == (0.0, 0.0, 0.0)


def test_delta_works_on_case_objects() -> None:
    base = [{"ok": True}, {"ok": False}, {"ok": True}]
    cand = [{"ok": True}, {"ok": True}, {"ok": True}]

    def ok_rate(cases: Sequence[dict[str, bool]]) -> float:
        return sum(c["ok"] for c in cases) / len(cases)

    delta, lo, hi = paired_cluster_delta(base, cand, ok_rate, resamples=100, seed=3)
    assert delta == pytest.approx(1 / 3)
    assert 0.0 <= lo <= hi <= 1.0


def test_delta_rejects_unequal_lengths() -> None:
    with pytest.raises(ValueError, match="same length"):
        paired_cluster_delta(BASE, CAND[:-1], _rate, resamples=10, seed=0)


def test_delta_rejects_empty_and_zero_resamples() -> None:
    with pytest.raises(ValueError, match="no cases"):
        paired_cluster_delta([], [], _rate, resamples=10, seed=0)
    with pytest.raises(ValueError, match="resamples"):
        paired_cluster_delta(BASE, CAND, _rate, resamples=0, seed=0)


def test_seed_from_is_first_eight_bytes_of_sha256() -> None:
    digest = hashlib.sha256(b"cases-abcBASE-1CAND-2").digest()
    assert seed_from("cases-abc", "BASE-1", "CAND-2") == int.from_bytes(digest[:8], "big")
    assert seed_from("cases-abc", "BASE-1", "CAND-2") != seed_from("cases-abc", "BASE-1", "CAND-3")
    assert 0 <= seed_from() < 2**64
