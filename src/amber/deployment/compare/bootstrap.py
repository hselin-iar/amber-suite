"""Paired case bootstrap of parity deltas (DOC3-private_deployment §P.3.8 "Confidence intervals").

Case indices are resampled with replacement from the common case list, the same indices for both
runs, so the pairing is kept (`amber.core.domain.stats.paired_cluster_delta`, A-DP-5). The seed is
the first 8 bytes of sha256(case_set_hash || baseline id || candidate id): a rerun reproduces the
interval without a seed field. Fewer than 2 cases, or a stat with no value on one side, gives
`delta_ci95 = None` (§P.6 T-5); a resample where the stat is undefined makes the interval None.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence

from amber.core.contract.tasks.deployment import ParityRow
from amber.core.domain.stats import paired_cluster_delta, seed_from
from amber.deployment.compare.align import CaseAgg
from amber.deployment.compare.metrics import MetricCell, Stat, to_decimal

__all__ = ["MIN_CASES", "bootstrap_cells", "paired_cluster_delta", "seed_for"]

MIN_CASES = 2


def seed_for(case_set_hash: str, baseline_id: str, candidate_id: str) -> int:
    return seed_from(case_set_hash, baseline_id, candidate_id)


def _nan_stat(stat: Stat) -> Callable[[Sequence[CaseAgg]], float]:
    def wrapped(aggs: Sequence[CaseAgg]) -> float:
        value = stat(aggs)
        return math.nan if value is None else value

    return wrapped


def bootstrap_cells(
    cells: Sequence[MetricCell],
    base: Sequence[CaseAgg],
    cand: Sequence[CaseAgg],
    *,
    resamples: int,
    seed: int,
) -> list[ParityRow]:
    """Rows with `delta_ci95` filled where a paired interval exists."""
    rows: list[ParityRow] = []
    for cell in cells:
        row = cell.row
        if (
            cell.stat is None
            or row.baseline_value is None
            or row.candidate_value is None
            or len(base) < MIN_CASES
        ):
            rows.append(row)
            continue
        _, lo, hi = paired_cluster_delta(base, cand, _nan_stat(cell.stat), resamples, seed)
        d_lo, d_hi = to_decimal(lo), to_decimal(hi)
        ok = not (math.isnan(lo) or math.isnan(hi)) and d_lo is not None and d_hi is not None
        ci = (d_lo, d_hi) if ok else None
        rows.append(row.model_copy(update={"delta_ci95": ci}))
    return rows
