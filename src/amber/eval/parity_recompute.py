"""Independent recompute of parity rows from raw `EvalCaseResult` files (DOC3-private_deployment
§P.10 scorer `parity_row_agreement`).

A second implementation of the rows `deployment.compare_runs` reports, written from the DOC3
§P.3.8 text alone (the "Alignment" paragraph and the "Metrics" table) and from the
`EvalItemResult` field docs, without importing or reading `amber.deployment`: if the two disagree,
one of them is wrong. Intervals and flags are not recomputed (the bootstrap and the rule pack are
not part of the row values).

Rules taken from §P.3.8, with the reading used where the text leaves a choice:
- Alignment: items align on (case_id, specialist, subject_key); repeats of one case are grouped
  per run. Gold keys the run did not emit arrive as `finding_type=None` entries written by the
  harness, so every gold key is in both runs. An input where a gold item (`correct` not None, or
  a `finding_type=None` entry) of one run has no item with its subject_key in the other run's
  same case, specialist and repeat is refused (`ParityInputIncomplete`): a lost item would
  otherwise lower that run's dangerous-error count. An extra (`correct` None) is not gold.
- `per_field_accuracy`: fields scored exact/tolerance_ok over gold fields (exact, tolerance_ok,
  wrong, omitted), per field_type and over all ("_all").
- `hallucinated_field_rate`: fields scored hallucinated over emitted fields (exact, tolerance_ok,
  wrong, hallucinated).
- `per_item_agreement`: keys with a finding in both runs whose majority outcome digest is equal,
  over those keys; candidate value only.
- `agreement_2x2`: over keys with a gold row in either run, right = right in more than half the
  repeats (`majority`) or in all (`all`).
- `abstention_rate_*`: abstained case runs over case runs, split by `case_answerable`.
- `dangerous_error_rate`: keys with `dangerous_error` in any repeat (or a majority, when
  `dangerous_any_repeat` is false) over the keys of both runs ("on the same items"); counts kept.
- `unsupported_claim_rate`: unsupported_claims / claims_total; always reported when either run
  has items ("must be 0 in both"), a run with no claims giving a null value.
- `verifier_pass_rate`: claims_first_pass_verified / claims_total.
- json flags: share of items whose flag is true among items that carry it.
- `pass3_rate`: gold keys right in every repeat over gold keys.
- latency: numpy linear percentiles of the pooled samples per scope, cold and warm apart.
- `tokens_per_s`, `vram_peak_mb`, `ctx_tokens`: median over the candidate's recorded values.
- process metrics: only for agentic_vs_pipeline / prompt_versions; any missing value -> null.
- `n_items`: distinct (case, subject_key) in either run with the metric's input; cases for case
  level metrics.

Output: `{(specialist, field_type, metric, scope, cold): RecomputedRow}`.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal

import numpy as np

from amber.core.contract.tasks.deployment import EvalCaseResult, EvalItemResult

__all__ = ["ParityInputIncomplete", "RecomputedRow", "RowKey", "recompute_parity"]

RowKey = tuple[str, str, str, str | None, bool | None]
_Q = Decimal("0.000001")
_GOLD = ("exact", "tolerance_ok", "wrong", "omitted")
_RIGHT = ("exact", "tolerance_ok")
_EMITTED = ("exact", "tolerance_ok", "wrong", "hallucinated")
_SCOPES = ("per_llm_call", "per_specialist_run", "end_to_end")
_PROCESS_KINDS = ("agentic_vs_pipeline", "prompt_versions")


class ParityInputIncomplete(ValueError):
    """A gold item of one run has no counterpart in the other run (see the module rules)."""


@dataclass(frozen=True)
class RecomputedRow:
    baseline_value: Decimal | None
    candidate_value: Decimal | None
    n_items: int
    counts: dict[str, int] | None = None


def _q(x: float | None) -> Decimal | None:
    return None if x is None else Decimal(repr(float(x))).quantize(_Q)


def _frac(k: float, n: float) -> float | None:
    return k / n if n else None


# per run: specialist -> case_id -> list of results ordered by repeat
_Run = dict[str, dict[str, list[EvalCaseResult]]]


def _index(cases: Iterable[EvalCaseResult]) -> _Run:
    out: _Run = defaultdict(lambda: defaultdict(list))
    for c in cases:
        out[c.specialist][c.case_id].append(c)
    for per_case in out.values():
        for runs in per_case.values():
            runs.sort(key=lambda c: c.repeat)
    return out


def _items(runs: Sequence[EvalCaseResult]) -> dict[str, list[EvalItemResult | None]]:
    keys = sorted({i.subject_key for r in runs for i in r.items})
    table: dict[str, list[EvalItemResult | None]] = {k: [None] * len(runs) for k in keys}
    for idx, r in enumerate(runs):
        for i in r.items:
            table[i.subject_key][idx] = i
    return table


def _all_items(
    run: dict[str, list[EvalCaseResult]],
) -> list[tuple[str, str, list[EvalItemResult | None]]]:
    return [
        (case_id, sk, reps)
        for case_id, runs in sorted(run.items())
        for sk, reps in _items(runs).items()
    ]


def _present(reps: Sequence[EvalItemResult | None]) -> list[EvalItemResult]:
    return [r for r in reps if r is not None]


def _right(reps: Sequence[EvalItemResult | None], rule: str) -> bool:
    good = sum(1 for r in reps if r is not None and r.correct is True)
    if not reps:
        return False
    return good == len(reps) if rule == "all" else 2 * good > len(reps)


def _majority_digest(reps: Sequence[EvalItemResult | None]) -> str | None:
    c = Counter(
        r.outcome_digest for r in reps if r is not None and r.finding_type and r.outcome_digest
    )
    if not c:
        return None
    digest, n = c.most_common(1)[0]
    return digest if 2 * n > len(reps) else None


def _field_rates(
    items: list[tuple[str, str, list[EvalItemResult | None]]], ft: str
) -> float | None:
    scores = [
        s.score
        for _, _, reps in items
        for r in _present(reps)
        for s in r.field_scores
        if (ft == "_all" or s.field_type == ft) and s.score in _GOLD
    ]
    return _frac(sum(s in _RIGHT for s in scores), len(scores))


def _pctl(values: list[float], q: float) -> float | None:
    return float(np.percentile(np.asarray(values, dtype=float), q)) if values else None


def _latency(run: dict[str, list[EvalCaseResult]], scope: str, cold: bool) -> list[float]:
    vals: list[float] = []
    for runs in run.values():
        for r in runs:
            if r.latency.cold != cold:
                continue
            if scope == "per_llm_call":
                vals += [float(v) for v in r.latency.per_llm_call_ms]
            elif scope == "per_specialist_run":
                vals.append(float(r.latency.specialist_run_ms))
            elif r.latency.end_to_end_ms is not None:
                vals.append(float(r.latency.end_to_end_ms))
    return vals


def _require_gold_counterparts(
    left: Sequence[EvalCaseResult], right: Sequence[EvalCaseResult], left_name: str
) -> None:
    held: dict[tuple[str, str, int], frozenset[str]] = {}
    for r in right:
        held[(r.case_id, r.specialist, r.repeat)] = frozenset(i.subject_key for i in r.items)
    for c in left:
        there = held.get((c.case_id, c.specialist, c.repeat), frozenset())
        for i in c.items:
            gold = i.finding_type is None or i.correct is not None
            if gold and i.subject_key not in there:
                raise ParityInputIncomplete(
                    f"{left_name} gold key {i.subject_key} of {c.case_id}/{c.specialist} repeat "
                    f"{c.repeat} has no item in the other run"
                )


def recompute_parity(
    base_cases: Sequence[EvalCaseResult],
    cand_cases: Sequence[EvalCaseResult],
    *,
    comparison_kind: str = "cloud_vs_private",
    latency_scopes: Sequence[str] = _SCOPES,
    item_rule: str = "majority",
    dangerous_any_repeat: bool = True,
) -> dict[RowKey, RecomputedRow]:
    _require_gold_counterparts(base_cases, cand_cases, "baseline")
    _require_gold_counterparts(cand_cases, base_cases, "candidate")
    base, cand = _index(base_cases), _index(cand_cases)
    out: dict[RowKey, RecomputedRow] = {}

    def put(
        key: RowKey, b: float | None, c: float | None, n: int, counts: dict[str, int] | None = None
    ) -> None:
        if b is None and c is None and counts is None:
            return
        out[key] = RecomputedRow(_q(b), _q(c), n, counts)

    for spec in sorted(set(base) | set(cand)):
        b_run, c_run = base.get(spec, {}), cand.get(spec, {})
        b_items, c_items = _all_items(b_run), _all_items(c_run)
        both = b_items + c_items

        field_types = sorted(
            {
                s.field_type
                for _, _, reps in both
                for r in _present(reps)
                for s in r.field_scores
                if s.score in _GOLD
            }
        )
        for ft in ["_all", *field_types]:
            n = len(
                {
                    (case_id, sk)
                    for case_id, sk, reps in both
                    if any(
                        s.score in _GOLD and (ft == "_all" or s.field_type == ft)
                        for r in _present(reps)
                        for s in r.field_scores
                    )
                }
            )
            put(
                (spec, ft, "per_field_accuracy", None, None),
                _field_rates(b_items, ft),
                _field_rates(c_items, ft),
                n,
            )

        def halluc(items: list[tuple[str, str, list[EvalItemResult | None]]]) -> float | None:
            em = [
                s.score
                for _, _, reps in items
                for r in _present(reps)
                for s in r.field_scores
                if s.score in _EMITTED
            ]
            return _frac(em.count("hallucinated"), len(em))

        n_em = len(
            {
                (c, sk)
                for c, sk, reps in both
                if any(s.score in _EMITTED for r in _present(reps) for s in r.field_scores)
            }
        )
        put(
            (spec, "_all", "hallucinated_field_rate", None, None),
            halluc(b_items),
            halluc(c_items),
            n_em,
        )

        b_map = {(c, sk): reps for c, sk, reps in b_items}
        c_map = {(c, sk): reps for c, sk, reps in c_items}
        n_rep = max((len(r) for r in b_run.values()), default=0)
        keys = sorted(set(b_map) | set(c_map))
        shared = [
            k
            for k in keys
            if any(r is not None and r.finding_type for r in b_map.get(k, []))
            and any(r is not None and r.finding_type for r in c_map.get(k, []))
        ]
        if shared:
            agree = 0
            for k in shared:
                d = _majority_digest(b_map[k])
                if d is not None and d == _majority_digest(c_map[k]):
                    agree += 1
            put(
                (spec, "_all", "per_item_agreement", None, None),
                None,
                agree / len(shared),
                len(shared),
            )
        gold_keys = [
            k
            for k in keys
            if any(
                r is not None and r.correct is not None
                for r in [*b_map.get(k, []), *c_map.get(k, [])]
            )
        ]
        if gold_keys:
            tally = {"both_right": 0, "baseline_only": 0, "candidate_only": 0, "both_wrong": 0}
            for k in gold_keys:
                bo = _right(b_map.get(k, [None] * n_rep), item_rule)
                co = _right(c_map.get(k, [None] * n_rep), item_rule)
                name = {
                    (True, True): "both_right",
                    (True, False): "baseline_only",
                    (False, True): "candidate_only",
                }.get((bo, co), "both_wrong")
                tally[name] += 1
            put((spec, "_all", "agreement_2x2", None, None), None, None, len(gold_keys), tally)

        for flag, metric in (
            (True, "abstention_rate_answerable"),
            (False, "abstention_rate_unanswerable"),
        ):

            def abst(run: dict[str, list[EvalCaseResult]], flag: bool = flag) -> float | None:
                rows = [r for runs in run.values() for r in runs if r.case_answerable == flag]
                return _frac(sum(1 for r in rows if r.abstained), len(rows))

            n_cases = sum(1 for runs in b_run.values() if runs[0].case_answerable == flag)
            put((spec, "_all", metric, None, None), abst(b_run), abst(c_run), n_cases)

        def danger(m: dict[tuple[str, str], list[EvalItemResult | None]]) -> int:
            total = 0
            for reps in m.values():
                hits = sum(1 for r in reps if r is not None and r.dangerous_error)
                total += hits > 0 if dangerous_any_repeat else 2 * hits > len(reps)
            return total

        kb, kc, n_union = danger(b_map), danger(c_map), len(keys)
        put(
            (spec, "_all", "dangerous_error_rate", None, None),
            _frac(kb, n_union),
            _frac(kc, n_union),
            n_union,
            {"baseline": kb, "candidate": kc, "items": n_union},
        )

        def claim(
            items: list[tuple[str, str, list[EvalItemResult | None]]], attr: str
        ) -> float | None:
            rs = [r for _, _, reps in items for r in _present(reps)]
            return _frac(sum(getattr(r, attr) for r in rs), sum(r.claims_total for r in rs))

        n_cl = len(
            {(c, sk) for c, sk, reps in both if any(r.claims_total > 0 for r in _present(reps))}
        )
        if any(_present(reps) for _, _, reps in both):
            out[(spec, "_all", "unsupported_claim_rate", None, None)] = RecomputedRow(
                _q(claim(b_items, "unsupported_claims")),
                _q(claim(c_items, "unsupported_claims")),
                n_cl,
            )
        put(
            (spec, "_all", "verifier_pass_rate", None, None),
            claim(b_items, "claims_first_pass_verified"),
            claim(c_items, "claims_first_pass_verified"),
            n_cl,
        )
        for metric, attr in (
            ("json_valid_first_try", "json_valid_first_try"),
            ("json_valid_after_repair", "json_valid_after_repair"),
            ("wrong_valid_schema_rate", "wrong_valid_schema"),
        ):

            def flag_rate(
                items: list[tuple[str, str, list[EvalItemResult | None]]], attr: str = attr
            ) -> float | None:
                fs = [
                    getattr(r, attr)
                    for _, _, reps in items
                    for r in _present(reps)
                    if getattr(r, attr) is not None
                ]
                return _frac(sum(1 for f in fs if f), len(fs))

            n_f = len(
                {
                    (c, sk)
                    for c, sk, reps in both
                    if any(getattr(r, attr) is not None for r in _present(reps))
                }
            )
            put((spec, "_all", metric, None, None), flag_rate(b_items), flag_rate(c_items), n_f)

        def p3(items: list[tuple[str, str, list[EvalItemResult | None]]]) -> float | None:
            g = [
                reps
                for _, _, reps in items
                if any(r is not None and r.correct is not None for r in reps)
            ]
            return _frac(sum(1 for reps in g if _right(reps, "all")), len(g))

        n_g = len(
            {(c, sk) for c, sk, reps in both if any(r.correct is not None for r in _present(reps))}
        )
        put((spec, "_all", "pass3_rate", None, None), p3(b_items), p3(c_items), n_g)

        n_all = len(b_run)
        for scope in latency_scopes:
            for cold in (False, True):
                bl, cl = _latency(b_run, scope, cold), _latency(c_run, scope, cold)
                put(
                    (spec, "_all", "latency_p50_ms", scope, cold),
                    _pctl(bl, 50),
                    _pctl(cl, 50),
                    n_all,
                )
                put(
                    (spec, "_all", "latency_p95_ms", scope, cold),
                    _pctl(bl, 95),
                    _pctl(cl, 95),
                    n_all,
                )
        for metric in ("tokens_per_s", "vram_peak_mb", "ctx_tokens"):
            vals = [
                float(getattr(r, metric))
                for runs in c_run.values()
                for r in runs
                if getattr(r, metric) is not None
            ]
            if vals:
                put((spec, "_all", metric, None, None), None, float(np.median(vals)), n_all)
        if comparison_kind in _PROCESS_KINDS:
            for metric, attr, per_item in (
                ("tool_calls_per_item", "tool_calls", True),
                ("repairs_per_item", "repairs", True),
                ("budget_tokens_used", "tokens_used", False),
                ("cost_estimate_usd", "cost_usd", False),
            ):

                def proc(
                    run: dict[str, list[EvalCaseResult]],
                    attr: str = attr,
                    per_item: bool = per_item,
                ) -> float | None:
                    rs = [r for runs in run.values() for r in runs]
                    vals = [getattr(r.latency, attr) for r in rs]
                    if not rs or any(v is None for v in vals):
                        return None
                    denom = sum(len(r.items) for r in rs) if per_item else len(rs)
                    return _frac(float(sum(vals)), denom)

                out[(spec, "_all", metric, None, None)] = RecomputedRow(
                    _q(proc(b_run)), _q(proc(c_run)), n_all
                )
    return out
