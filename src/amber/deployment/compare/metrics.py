"""One pure function per `ParityMetric` (DOC3-private_deployment §P.3.8 "Metrics").

Each stat is `f(per_case: Sequence[CaseAgg]) -> float | None` over one run's cases (repeats
collapsed); None when the metric has no denominator. `compute_metrics` builds the specialist's
cells: the row (values, delta, n_items) plus the stat the bootstrap re-runs on resampled cases.
Rates pool every repeat of every case. Omission is scored apart from hallucination; schema
validity is reported apart from accuracy. Nothing here opens an answer key or a price: only
scorer booleans, digests, counts and latencies written by the harness.

Definitions this module fixes where DOC3 leaves a choice (`eval/parity_recompute.py` re-derives
them independently):
- items = distinct (case, subject_key) on that side; `n_items` = items (or cases, for case-level
  metrics) in the union of both runs.
- `per_item_agreement`: items emitted on both sides whose majority digest is equal on both sides
  (`side_digest`); reported as the candidate value, baseline null.
- `agreement_2x2`: over items with a gold row on either side, right per `item_right`.
- `unsupported_claim_rate`: emitted whenever either run has items, even with no claim measured
  (a null side is flagged `review` in `tolerances.py`, so the invariant is never silently skipped).
- `dangerous_error_rate`: dangerous items over the union of both runs' items (an item a run lacks
  is not dangerous for it), so PD-20 compares counts on the same items.
- latency: percentiles (numpy linear) of pooled samples per scope, split warm/cold.
- `tokens_per_s`, `vram_peak_mb`, `ctx_tokens`: median of the candidate's recorded values.
- process metrics (only `agentic_vs_pipeline`, `prompt_versions`): per item-repeat for tool calls
  and repairs, per case-repeat for tokens and cost; a missing value anywhere -> null.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from statistics import median

import numpy as np

from amber.core.contract.tasks.deployment import (
    ComparisonKind,
    EvalItemResult,
    LatencyScope,
    ParityMetric,
    ParityRow,
)
from amber.deployment.compare.align import (
    AlignedItem,
    CaseAgg,
    ItemRightRule,
    item_right,
    side_digest,
)

__all__ = [
    "ALL",
    "MetricCell",
    "Stat",
    "compute_metrics",
    "dangerous_counts",
    "to_decimal",
]

ALL = "_all"
GOLD_SCORES = frozenset({"exact", "tolerance_ok", "wrong", "omitted"})
RIGHT_SCORES = frozenset({"exact", "tolerance_ok"})
EMITTED_SCORES = frozenset({"exact", "tolerance_ok", "wrong", "hallucinated"})
PROCESS_KINDS: frozenset[str] = frozenset({"agentic_vs_pipeline", "prompt_versions"})
_Q = Decimal("0.000001")

Stat = Callable[[Sequence[CaseAgg]], float | None]


@dataclass
class MetricCell:
    """One parity cell before the bootstrap and the flags. `stat` is None for paired-only or
    candidate-only metrics (no paired delta to resample)."""

    row: ParityRow
    stat: Stat | None = None
    extra: dict[str, int] = field(default_factory=dict[str, int])


def to_decimal(x: float | int | None) -> Decimal | None:
    return None if x is None else Decimal(repr(float(x))).quantize(_Q)


def _ratio(k: int, n: int) -> float | None:
    return None if n == 0 else k / n


def _repeats(aggs: Sequence[CaseAgg]) -> Iterator[EvalItemResult]:
    for a in aggs:
        for reps in a.items.values():
            yield from (r for r in reps if r is not None)


# --- item and field rates -----------------------------------------------------------------------


def field_accuracy(field_type: str) -> Stat:
    def stat(aggs: Sequence[CaseAgg]) -> float | None:
        k = n = 0
        for r in _repeats(aggs):
            for s in r.field_scores:
                if field_type in (ALL, s.field_type) and s.score in GOLD_SCORES:
                    n += 1
                    k += s.score in RIGHT_SCORES
        return _ratio(k, n)

    return stat


def hallucinated_field_rate(aggs: Sequence[CaseAgg]) -> float | None:
    scores = [s.score for r in _repeats(aggs) for s in r.field_scores if s.score in EMITTED_SCORES]
    return _ratio(sum(s == "hallucinated" for s in scores), len(scores))


def claims_rate(numerator: Callable[[EvalItemResult], int]) -> Stat:
    def stat(aggs: Sequence[CaseAgg]) -> float | None:
        rows = list(_repeats(aggs))
        return _ratio(sum(numerator(r) for r in rows), sum(r.claims_total for r in rows))

    return stat


def flag_rate(attr: str) -> Stat:
    def stat(aggs: Sequence[CaseAgg]) -> float | None:
        flags = [getattr(r, attr) for r in _repeats(aggs) if getattr(r, attr) is not None]
        return _ratio(sum(bool(f) for f in flags), len(flags))

    return stat


def pass3_rate(aggs: Sequence[CaseAgg]) -> float | None:
    gold = [
        reps
        for a in aggs
        for reps in a.items.values()
        if any(r is not None and r.correct is not None for r in reps)
    ]
    return _ratio(sum(item_right(reps, "all") for reps in gold), len(gold))


def abstention_rate(answerable: bool) -> Stat:
    def stat(aggs: Sequence[CaseAgg]) -> float | None:
        runs = [r for a in aggs if a.answerable is answerable for r in a.runs]
        return _ratio(sum(r.abstained for r in runs), len(runs))

    return stat


def _dangerous(reps: Sequence[EvalItemResult | None], any_repeat: bool) -> bool:
    hits = sum(1 for r in reps if r is not None and r.dangerous_error)
    return hits > 0 if any_repeat else hits * 2 > len(reps)


def dangerous_counts(aggs: Sequence[CaseAgg], any_repeat: bool) -> int:
    return sum(_dangerous(reps, any_repeat) for a in aggs for reps in a.items.values())


def _union_items(base: Sequence[CaseAgg], cand: Sequence[CaseAgg]) -> int:
    keys = {(a.case_id, sk) for a in base for sk in a.items}
    keys |= {(a.case_id, sk) for a in cand for sk in a.items}
    return len(keys)


# --- latency and resources ----------------------------------------------------------------------


def latency_samples(aggs: Sequence[CaseAgg], scope: LatencyScope, cold: bool) -> list[float]:
    out: list[float] = []
    for a in aggs:
        for r in a.runs:
            lat = r.latency
            if lat.cold is not cold:
                continue
            if scope == "per_llm_call":
                out.extend(float(x) for x in lat.per_llm_call_ms)
            elif scope == "per_specialist_run":
                out.append(float(lat.specialist_run_ms))
            elif lat.end_to_end_ms is not None:
                out.append(float(lat.end_to_end_ms))
    return out


def latency_stat(scope: LatencyScope, cold: bool, q: float) -> Stat:
    def stat(aggs: Sequence[CaseAgg]) -> float | None:
        samples = latency_samples(aggs, scope, cold)
        return float(np.percentile(samples, q)) if samples else None

    return stat


def resource_median(attr: str) -> Stat:
    def stat(aggs: Sequence[CaseAgg]) -> float | None:
        vals = [
            float(getattr(r, attr)) for a in aggs for r in a.runs if getattr(r, attr) is not None
        ]
        return float(median(vals)) if vals else None

    return stat


def process_stat(attr: str, per_item: bool) -> Stat:
    def stat(aggs: Sequence[CaseAgg]) -> float | None:
        runs = [r for a in aggs for r in a.runs]
        vals = [getattr(r.latency, attr) for r in runs]
        if not runs or any(v is None for v in vals):
            return None
        total = float(sum(vals))
        n = sum(len(r.items) for r in runs) if per_item else len(runs)
        return _ratio_f(total, n)

    return stat


def _ratio_f(total: float, n: int) -> float | None:
    return None if n == 0 else total / n


# --- cells ---------------------------------------------------------------------------------------


def _row(
    specialist: str,
    metric: ParityMetric,
    base: float | None,
    cand: float | None,
    n_items: int,
    *,
    field_type: str = ALL,
    scope: LatencyScope | None = None,
    cold: bool | None = None,
    counts: dict[str, int] | None = None,
) -> ParityRow:
    b, c = to_decimal(base), to_decimal(cand)
    return ParityRow(
        specialist=specialist,  # type: ignore[arg-type]
        field_type=field_type,
        metric=metric,
        baseline_value=b,
        candidate_value=c,
        delta=None if b is None or c is None else c - b,
        delta_ci95=None,
        n_items=n_items,
        tolerance=None,
        flag="none",
        counts=counts,
        scope=scope,
        cold=cold,
    )


def _paired(
    specialist: str,
    metric: ParityMetric,
    stat: Stat,
    base: Sequence[CaseAgg],
    cand: Sequence[CaseAgg],
    n_items: int,
    *,
    field_type: str = ALL,
    scope: LatencyScope | None = None,
    cold: bool | None = None,
) -> MetricCell | None:
    b, c = stat(base), stat(cand)
    if b is None and c is None:
        return None
    row = _row(specialist, metric, b, c, n_items, field_type=field_type, scope=scope, cold=cold)
    return MetricCell(row, stat)


def _field_types(aggs: Sequence[CaseAgg]) -> set[str]:
    return {s.field_type for r in _repeats(aggs) for s in r.field_scores if s.score in GOLD_SCORES}


def _items_with(
    aggs: Sequence[CaseAgg], pred: Callable[[EvalItemResult], bool]
) -> set[tuple[str, str]]:
    return {
        (a.case_id, sk)
        for a in aggs
        for sk, reps in a.items.items()
        if any(r is not None and pred(r) for r in reps)
    }


def compute_metrics(
    specialist: str,
    base: Sequence[CaseAgg],
    cand: Sequence[CaseAgg],
    aligned: Sequence[AlignedItem],
    *,
    comparison_kind: ComparisonKind,
    latency_scopes: Sequence[LatencyScope],
    item_rule: ItemRightRule,
    dangerous_any_repeat: bool,
) -> list[MetricCell]:
    """Cells of one specialist. `base` and `cand` hold the same cases in the same order."""
    cells: list[MetricCell] = []

    def add(cell: MetricCell | None) -> None:
        if cell is not None:
            cells.append(cell)

    both = (*base, *cand)
    for ft in [ALL, *sorted(_field_types(both))]:
        n = len(
            _items_with(
                both,
                lambda r, ft=ft: any(
                    s.score in GOLD_SCORES and ft in (ALL, s.field_type) for s in r.field_scores
                ),
            )
        )
        add(
            _paired(
                specialist, "per_field_accuracy", field_accuracy(ft), base, cand, n, field_type=ft
            )
        )
    n_emit = len(
        _items_with(both, lambda r: any(s.score in EMITTED_SCORES for s in r.field_scores))
    )
    add(_paired(specialist, "hallucinated_field_rate", hallucinated_field_rate, base, cand, n_emit))

    shared = [i for i in aligned if i.kind == "both"]
    if shared:
        agree = sum(
            1 for i in shared if (d := side_digest(i.base)) is not None and d == side_digest(i.cand)
        )
        cells.append(
            MetricCell(
                _row(specialist, "per_item_agreement", None, agree / len(shared), len(shared))
            )
        )
    gold = [
        i
        for i in aligned
        if any(r is not None and r.correct is not None for r in (*i.base, *i.cand))
    ]
    if gold:
        counts = {"both_right": 0, "baseline_only": 0, "candidate_only": 0, "both_wrong": 0}
        for i in gold:
            b_ok, c_ok = item_right(i.base, item_rule), item_right(i.cand, item_rule)
            key = (
                "both_right"
                if b_ok and c_ok
                else "baseline_only"
                if b_ok
                else "candidate_only"
                if c_ok
                else "both_wrong"
            )
            counts[key] += 1
        cells.append(
            MetricCell(_row(specialist, "agreement_2x2", None, None, len(gold), counts=counts))
        )

    for answerable, metric in (
        (True, "abstention_rate_answerable"),
        (False, "abstention_rate_unanswerable"),
    ):
        n_cases = sum(1 for a in base if a.answerable is answerable)
        add(_paired(specialist, metric, abstention_rate(answerable), base, cand, n_cases))  # type: ignore[arg-type]

    n_union = _union_items(base, cand)
    kb, kc = (
        dangerous_counts(base, dangerous_any_repeat),
        dangerous_counts(cand, dangerous_any_repeat),
    )

    cells.append(
        MetricCell(
            _row(
                specialist,
                "dangerous_error_rate",
                _ratio(kb, n_union),
                _ratio(kc, n_union),
                n_union,
                counts={"baseline": kb, "candidate": kc, "items": n_union},
            ),
            None,
        )
    )
    n_claims = len(_items_with(both, lambda r: r.claims_total > 0))
    unsupported = claims_rate(lambda r: r.unsupported_claims)
    if any(True for _ in _repeats(both)):
        # The must-be-0 invariant is reported even when no claim was measured: a side with
        # items and no claims gives a null value, which the flags mark `review` (not measured).
        cells.append(
            MetricCell(
                _row(
                    specialist,
                    "unsupported_claim_rate",
                    unsupported(base),
                    unsupported(cand),
                    n_claims,
                ),
                unsupported,
            )
        )
    add(
        _paired(
            specialist,
            "verifier_pass_rate",
            claims_rate(lambda r: r.claims_first_pass_verified),
            base,
            cand,
            n_claims,
        )
    )
    for metric, attr in (
        ("json_valid_first_try", "json_valid_first_try"),
        ("json_valid_after_repair", "json_valid_after_repair"),
        ("wrong_valid_schema_rate", "wrong_valid_schema"),
    ):
        n_flag = len(_items_with(both, lambda r, attr=attr: getattr(r, attr) is not None))
        add(_paired(specialist, metric, flag_rate(attr), base, cand, n_flag))  # type: ignore[arg-type]
    n_gold = len(_items_with(both, lambda r: r.correct is not None))
    add(_paired(specialist, "pass3_rate", pass3_rate, base, cand, n_gold))

    n_cases_all = len(base)
    for scope in latency_scopes:
        for cold in (False, True):
            for metric, q in (("latency_p50_ms", 50.0), ("latency_p95_ms", 95.0)):
                add(
                    _paired(
                        specialist,
                        metric,  # type: ignore[arg-type]
                        latency_stat(scope, cold, q),
                        base,
                        cand,
                        n_cases_all,
                        scope=scope,
                        cold=cold,
                    )
                )
    for metric in ("tokens_per_s", "vram_peak_mb", "ctx_tokens"):
        value = resource_median(metric)(cand)
        if value is not None:
            cells.append(MetricCell(_row(specialist, metric, None, value, n_cases_all)))  # type: ignore[arg-type]
    if comparison_kind in PROCESS_KINDS:
        for metric, attr, per_item in (
            ("tool_calls_per_item", "tool_calls", True),
            ("repairs_per_item", "repairs", True),
            ("budget_tokens_used", "tokens_used", False),
            ("cost_estimate_usd", "cost_usd", False),
        ):
            stat = process_stat(attr, per_item)
            cells.append(
                MetricCell(
                    _row(specialist, metric, stat(base), stat(cand), n_cases_all),  # type: ignore[arg-type]
                    stat,
                )
            )
    return cells
