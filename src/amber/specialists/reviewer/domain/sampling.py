"""`spot_check_pick` (§P.3.2, RC-8): reproducible per seed — pure."""

from __future__ import annotations

import hashlib
import math
import random
from collections.abc import Sequence
from decimal import Decimal

__all__ = ["spot_check_pick"]


def spot_check_pick(
    candidates: Sequence[str], rate: Decimal, seed: str, *, min_one: bool
) -> list[str]:
    """`ceil(rate x n)` ids, sampled with `Random(int(sha256(seed)[:16], 16))` over sorted ids."""
    pool = sorted(set(candidates))
    if not pool:
        return []
    n = math.ceil(rate * len(pool))
    if min_one:
        n = max(n, 1)
    rng = random.Random(int(hashlib.sha256(seed.encode()).hexdigest()[:16], 16))
    return sorted(rng.sample(pool, min(n, len(pool))))
