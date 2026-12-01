"""k=3 self-consistency sampling helper (DOC3-bid_leveling §P.3.4, §P.4, BL-8, BL-20)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from decimal import Decimal

__all__ = ["AgreementOutcome", "sample_k3"]


@dataclass(frozen=True)
class AgreementOutcome[T]:
    value: T
    ratio: Decimal
    votes: int
    samples: tuple[T, ...]
    passed: bool


async def sample_k3[T, K](
    sampler: Callable[[int], Awaitable[T]],
    *,
    key_fn: Callable[[T], K],
    min_ratio: Decimal = Decimal("0.6667"),
    k: int = 3,
) -> AgreementOutcome[T]:
    """Run `k` samples, compute majority agreement ratio, and verify `ratio >= min_ratio`."""
    if k < 1:
        raise ValueError("k must be >= 1")
    outputs: list[T] = []
    keys: list[K] = []
    for idx in range(k):
        out = await sampler(idx)
        outputs.append(out)
        keys.append(key_fn(out))

    counts = Counter(keys)
    winner_key, winner_votes = counts.most_common(1)[0]
    chosen = next(out for out, key in zip(outputs, keys, strict=True) if key == winner_key)
    ratio = (Decimal(winner_votes) / Decimal(k)).quantize(Decimal("0.0001"))
    return AgreementOutcome(
        value=chosen,
        ratio=ratio,
        votes=winner_votes,
        samples=tuple(outputs),
        passed=(ratio >= min_ratio),
    )
