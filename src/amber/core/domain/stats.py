"""Interval maths for eval and run comparison (DOC3-private_deployment §P.3.8, A-DP-5)."""

from __future__ import annotations

import hashlib
import math
from collections.abc import Callable, Sequence

import numpy as np

__all__ = ["paired_cluster_delta", "seed_from", "wilson_interval"]

_Z_95 = 1.959963984540054


def wilson_interval(k: int, n: int, z: float = _Z_95) -> tuple[float, float]:
    """Wilson score interval for k successes in n trials; (0.0, 0.0) when n == 0."""
    if n < 0 or k < 0 or k > n:
        raise ValueError(f"invalid binomial counts: k={k}, n={n}")
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    z2 = z * z
    denom = 1.0 + z2 / n
    center = (p + z2 / (2.0 * n)) / denom
    half = z * math.sqrt((p * (1.0 - p) + z2 / (4.0 * n)) / n) / denom
    return (max(0.0, center - half), min(1.0, center + half))


def paired_cluster_delta[T](
    base: Sequence[T],
    cand: Sequence[T],
    stat: Callable[[Sequence[T]], float],
    resamples: int,
    seed: int,
) -> tuple[float, float, float]:
    """(stat(cand) - stat(base), 2.5th, 97.5th percentile) over shared case-index resamples."""
    n = len(base)
    if len(cand) != n:
        raise ValueError(f"base and cand must have the same length: {n} != {len(cand)}")
    if n == 0:
        raise ValueError("no cases to compare")
    if resamples < 1:
        raise ValueError(f"resamples must be >= 1, got {resamples}")
    rng = np.random.default_rng(seed)
    rows: list[list[int]] = rng.integers(0, n, size=(resamples, n)).tolist()
    diffs = [stat([cand[i] for i in row]) - stat([base[i] for i in row]) for row in rows]
    lo, hi = np.percentile(diffs, [2.5, 97.5]).tolist()
    return (stat(cand) - stat(base), lo, hi)


def seed_from(*parts: str) -> int:
    """First 8 bytes (big-endian) of sha256 over the concatenated parts."""
    digest = hashlib.sha256("".join(parts).encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big")
