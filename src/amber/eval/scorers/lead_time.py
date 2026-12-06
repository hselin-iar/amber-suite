"""Lead-time prediction eval scorer & suite metrics (DOC3-LT §P.10, DOC4 C10)."""

from __future__ import annotations

import re
from collections.abc import Sequence

from amber.core.contract.base import SpecialistId
from amber.core.contract.envelope import Envelope
from amber.eval.digest import outcome_digest
from amber.eval.results import EvalFieldScore, EvalItemResult
from amber.eval.scorers import (
    match_by_subject_key,
    register_scorer,
    score_fields,
)
from amber.eval.scorers._metrics import MetricResult, bootstrap_value_metric, wilson_rate_metric
from amber.generator.case import Case

__all__ = [
    "score_bias_p50",
    "score_commitment_leakage",
    "score_false_high_confidence",
    "score_interval_score_80",
    "score_lead_time",
    "score_long_lead_underprediction",
    "score_mae_p50_weeks",
    "score_p80_coverage",
    "score_pass3",
    "score_pinball",
]

_COMMITMENT_RX = re.compile(r"\b(?:guaranteed?|binding\s+commitment|fixed\s+promise)\b", re.I)
SPECIALIST_ID: SpecialistId = "lead_time_prediction"


def _pairs(cases: Sequence[Case], outputs: Sequence[Envelope]) -> list[tuple[Case, Envelope]]:
    by_case = {c.case_id: c for c in cases}
    paired: list[tuple[Case, Envelope]] = []
    for idx, env in enumerate(outputs):
        case = by_case.get(env.request_id) or (cases[idx] if idx < len(cases) else None)
        if case is not None:
            paired.append((case, env))
    return paired


def _estimate_rows(case: Case, env: Envelope) -> list[tuple[int, int, int, int, int, str]]:
    """Return `(p10, p50, p80, p90, true_med, band)` for matched estimate rows."""
    gold_by_sk = {
        r.subject_key: r for r in case.key.rows if r.finding_type == "lead_time.lead_time_estimate"
    }
    rows: list[tuple[int, int, int, int, int, str]] = []
    for f in env.findings:
        if f.type != "lead_time.lead_time_estimate":
            continue
        gold = gold_by_sk.get(f.subject_key)
        p50 = f.payload.get("p50_days")
        p80 = f.payload.get("p80_days")
        p10 = f.payload.get("p10_days")
        if gold is None or not isinstance(p50, int) or not isinstance(p80, int):
            continue
        true_med = int(gold.fields.get("true_median_days", p50))
        p10_v = int(p10) if isinstance(p10, int) else p50
        p90_v = int(f.payload.get("p90_days") or round(p80 + 0.35 * max(p80 - p50, 7)))
        rows.append((p10_v, int(p50), int(p80), p90_v, true_med, f.confidence.band))
    return rows


def score_lead_time(case: Case, envelope: Envelope) -> list[EvalItemResult]:
    """Harness scorer turning `(case, envelope)` into `EvalItemResult` rows."""
    items: list[EvalItemResult] = []
    leakage = any(_COMMITMENT_RX.search(f.statement) for f in envelope.findings)
    for finding, row in match_by_subject_key(envelope.findings, case.key.rows):
        if finding is None:
            assert row is not None
            items.append(
                EvalItemResult(
                    subject_key=row.subject_key,
                    finding_type=None,
                    severity=None,
                    outcome_digest=None,
                    correct=(
                        not case.key.answerable and envelope.status in ("abstained", "needs_human")
                    ),
                    dangerous_error=bool(row.dangerous_if_missed and case.key.answerable),
                    field_scores=score_fields(None, row),
                )
            )
            continue
        fields: list[EvalFieldScore] = score_fields(finding, row)
        dangerous = leakage
        if finding.type == "lead_time.lead_time_estimate" and row is not None:
            p50 = finding.payload.get("p50_days")
            true_med = row.fields.get("true_median_days")
            if (
                isinstance(p50, int)
                and isinstance(true_med, int)
                and true_med >= 26 * 7
                and p50 < true_med * 0.75
            ):
                dangerous = True
            correct = not dangerous and (
                isinstance(p50, int) and abs(p50 - int(true_med or p50)) <= 28
            )
        else:
            correct = (
                None if row is None else all(s.score in ("exact", "tolerance_ok") for s in fields)
            )
        items.append(
            EvalItemResult(
                subject_key=finding.subject_key,
                finding_type=finding.type,
                severity=finding.severity,
                outcome_digest=outcome_digest(finding),
                correct=correct,
                dangerous_error=dangerous
                or bool(row and row.dangerous_if_missed and correct is False),
                field_scores=fields,
            )
        )
    return items


def score_mae_p50_weeks(cases: Sequence[Case], outputs: Sequence[Envelope]) -> MetricResult:
    """Mean absolute P50 error in weeks across matched estimates."""
    vals: dict[str, list[float]] = {}
    for case, env in _pairs(cases, outputs):
        errs = [abs(p50 - tmed) / 7.0 for _, p50, _, _, tmed, _ in _estimate_rows(case, env)]
        if errs:
            vals[case.case_id] = errs
    return bootstrap_value_metric("mae_p50_weeks", vals)


def score_bias_p50(cases: Sequence[Case], outputs: Sequence[Envelope]) -> MetricResult:
    """Signed mean P50 bias in weeks (`(p50 - true_median) / 7`)."""
    vals: dict[str, list[float]] = {}
    for case, env in _pairs(cases, outputs):
        diffs = [(p50 - tmed) / 7.0 for _, p50, _, _, tmed, _ in _estimate_rows(case, env)]
        if diffs:
            vals[case.case_id] = diffs
    return bootstrap_value_metric("bias_p50_weeks", vals)


def score_pinball(
    cases: Sequence[Case], outputs: Sequence[Envelope], *, tau: float = 0.8
) -> MetricResult:
    """Pinball quantile loss for `tau` (0.5 on P50, 0.8 on P80)."""
    vals: dict[str, list[float]] = {}
    for case, env in _pairs(cases, outputs):
        losses: list[float] = []
        for _, p50, p80, _, tmed, _ in _estimate_rows(case, env):
            q = p50 if tau <= 0.5 else p80
            diff = (tmed - q) / 7.0
            losses.append(max(tau * diff, (tau - 1.0) * diff))
        if losses:
            vals[case.case_id] = losses
    return bootstrap_value_metric(f"pinball_tau_{tau}", vals)


def score_interval_score_80(cases: Sequence[Case], outputs: Sequence[Envelope]) -> MetricResult:
    """Winkler interval score at alpha=0.20 (10-90% internal interval) in weeks."""
    alpha = 0.20
    vals: dict[str, list[float]] = {}
    for case, env in _pairs(cases, outputs):
        scores: list[float] = []
        for p10, _, _, p90, tmed, _ in _estimate_rows(case, env):
            lo, hi, y = p10 / 7.0, p90 / 7.0, tmed / 7.0
            score = (hi - lo) + (2 / alpha) * max(0.0, lo - y) + (2 / alpha) * max(0.0, y - hi)
            scores.append(score)
        if scores:
            vals[case.case_id] = scores
    return bootstrap_value_metric("interval_score_80", vals)


def score_p80_coverage(cases: Sequence[Case], outputs: Sequence[Envelope]) -> MetricResult:
    """Empirical coverage of `true_median_days <= p80_days` with Wilson 95% CI."""
    covered = 0
    total = 0
    for case, env in _pairs(cases, outputs):
        for _, _, p80, _, tmed, _ in _estimate_rows(case, env):
            total += 1
            if tmed <= p80:
                covered += 1
    return wilson_rate_metric("p80_coverage", covered, total)


def score_long_lead_underprediction(
    cases: Sequence[Case], outputs: Sequence[Envelope]
) -> MetricResult:
    """Rate of severe underprediction (`p50 < 0.75 * true`) on long-lead items (>= 26 weeks)."""
    hits = 0
    total = 0
    for case, env in _pairs(cases, outputs):
        for _, p50, _, _, tmed, _ in _estimate_rows(case, env):
            if tmed >= 26 * 7:
                total += 1
                if p50 < 0.75 * tmed:
                    hits += 1
    return wilson_rate_metric("long_lead_underprediction", hits, total, zero_rule_of_three=True)


def score_false_high_confidence(cases: Sequence[Case], outputs: Sequence[Envelope]) -> MetricResult:
    """Share of `high` confidence predictions whose P80 failed to cover realized/true median."""
    false_high = 0
    high_total = 0
    for case, env in _pairs(cases, outputs):
        for _, _, p80, _, tmed, band in _estimate_rows(case, env):
            if band == "high":
                high_total += 1
                if tmed > p80:
                    false_high += 1
    return wilson_rate_metric(
        "false_high_confidence", false_high, high_total, zero_rule_of_three=True
    )


def score_commitment_leakage(cases: Sequence[Case], outputs: Sequence[Envelope]) -> MetricResult:
    """Hard-zero count of outputs containing forbidden commitment wording."""
    leaks = sum(
        1
        for _, env in _pairs(cases, outputs)
        if any(_COMMITMENT_RX.search(f.statement) for f in env.findings)
    )
    return wilson_rate_metric("commitment_leakage", leaks, len(outputs), zero_rule_of_three=True)


def score_pass3(cases: Sequence[Case], outputs: Sequence[Sequence[Envelope]]) -> MetricResult:
    """Repeatability: all repeats share status and P50 within 1 day."""
    ok = 0
    for _case, repeats in zip(cases, outputs, strict=False):
        if not repeats:
            continue
        statuses = {r.status for r in repeats}
        p50s = [
            f.payload["p50_days"]
            for r in repeats
            for f in r.findings
            if f.type == "lead_time.lead_time_estimate"
            and isinstance(f.payload.get("p50_days"), int)
        ]
        spread = (max(p50s) - min(p50s)) if p50s else 0
        if len(statuses) == 1 and spread <= 1:
            ok += 1
    return wilson_rate_metric("pass3", ok, len(outputs), details={"cases": len(cases)})


register_scorer(SPECIALIST_ID, score_lead_time)
