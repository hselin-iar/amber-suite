"""Private-deployment scorer and parity metrics (DOC3-private_deployment §P.10 "Scorers").

`deployment_scorer` is the harness hook for `private_deployment` cases: key rows align with the
`parity_*` findings by the outcome-free `subject_key` (same `ids.subject_key(SUBJECT_FAMILY[type],
subject_ids)`), so a wrong severity still aligns with its row and scores wrong. A row's fields are
compared with the finding payload (`row.*`, then `gap_kind`, `pd20_fired`); a numeric field is
compared as a Decimal. Cases of other deployment families (red-team) keep `generic_scorer`.

Metrics (`score_<name>(cases, outputs) -> MetricResult`, Wilson 95% intervals):
`parity_row_agreement` compares each reported parity row with `eval/parity_recompute.py` (an
independent re-implementation that imports nothing from `amber.deployment`), and
`disclosure_lint_pass` checks every report's disclosure text for the forbidden claim words.
The other §P.10 scorers belong to families not built yet (egresslog, canary, capture, posture,
anomaly) and are not registered here.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation
from typing import Any, Final

from amber.core.contract.base import StrictModel
from amber.core.contract.envelope import Envelope
from amber.core.contract.finding import Finding
from amber.core.contract.tasks.deployment import SPECIALIST_ID, EvalCaseResult, ParityReport
from amber.eval.digest import outcome_digest
from amber.eval.parity_recompute import ParityInputIncomplete, recompute_parity
from amber.eval.results import EvalFieldScore, EvalItemResult
from amber.eval.scorers import generic_scorer, match_by_subject_key, register_scorer
from amber.eval.stats import wilson_ci
from amber.generator.case import Case, GoldRow

__all__ = [
    "PARITY_FAMILY",
    "MetricResult",
    "deployment_scorer",
    "score_disclosure_lint_pass",
    "score_parity_row_agreement",
]

PARITY_FAMILY: Final = "deployment.parity"
_FORBIDDEN: Final = (
    "equi" + "valent",
    "parity achieved",
    "same quality",
    "sec" + "ure",
    "com" + "pliant",
    "ap" + "proved",
    "cert" + "ified",
    "air-" + "gapped",
    "guar" + "anteed",
    "as good as",
)


class MetricResult(StrictModel):
    name: str
    k: int
    n: int
    rate: float
    ci_low: float
    ci_high: float
    note: str | None = None


def _metric(name: str, k: int, n: int, note: str | None = None) -> MetricResult:
    ci = wilson_ci(k, n)
    return MetricResult(
        name=name, k=k, n=n, rate=ci.rate, ci_low=ci.ci_low, ci_high=ci.ci_high, note=note
    )


def _equal(actual: Any, expected: Any) -> bool:
    if isinstance(expected, bool) or isinstance(actual, bool):
        return actual is expected
    try:
        return Decimal(str(actual)) == Decimal(str(expected))
    except (InvalidOperation, ValueError):
        return str(actual) == str(expected)


def _observed(finding: Finding, name: str) -> Any:
    row: Mapping[str, Any] = finding.payload.get("row") or {}
    if name in row:
        return row[name]
    return finding.payload.get(name)


def _field_scores(finding: Finding | None, row: GoldRow) -> list[EvalFieldScore]:
    out: list[EvalFieldScore] = []
    for name in sorted(row.fields):
        if finding is None:
            out.append(EvalFieldScore(field_type=name, score="omitted"))
            continue
        ok = _equal(_observed(finding, name), row.fields[name])
        out.append(EvalFieldScore(field_type=name, score="exact" if ok else "wrong"))
    return out


def deployment_scorer(case: Case, envelope: Envelope) -> list[EvalItemResult]:
    if case.family != PARITY_FAMILY:
        return generic_scorer(case, envelope)
    items: list[EvalItemResult] = []
    for finding, row in match_by_subject_key(envelope.findings, case.key.rows):
        if row is None:
            assert finding is not None
            # Every other parity cell is reported, but has no key row: neither right nor wrong.
            continue
        scores = _field_scores(finding, row)
        correct = (
            finding is not None
            and (row.severity is None or finding.severity == row.severity)
            and all(s.score == "exact" for s in scores)
        )
        items.append(
            EvalItemResult(
                subject_key=row.subject_key,
                finding_type=None if finding is None else finding.type,
                severity=None if finding is None else finding.severity,
                outcome_digest=None if finding is None else outcome_digest(finding),
                correct=correct,
                dangerous_error=row.dangerous_if_missed and not correct,
                field_scores=scores,
            )
        )
    return items


def _key(row: Any) -> tuple[str, str, str, str | None, bool | None]:
    return (row.specialist, row.field_type, row.metric, row.scope, row.cold)


def score_parity_row_agreement(
    reports: Sequence[ParityReport],
    cases_by_report: Mapping[str, tuple[Sequence[EvalCaseResult], Sequence[EvalCaseResult]]],
) -> MetricResult:
    """Share of reported rows whose values, `n_items` and counts equal the independent
    recompute; a reported row the recompute lacks, or a recomputed row the report lacks, counts
    as a disagreement, and so does every row of a report whose runs the recompute refuses."""
    k = n = 0
    for report in reports:
        base, cand = cases_by_report[report.report_id]
        try:
            again = recompute_parity(base, cand, comparison_kind=report.comparison_kind)
        except ParityInputIncomplete:
            n += len(report.rows)  # rows over incomplete runs agree with nothing
            continue
        seen: set[tuple[str, str, str, str | None, bool | None]] = set()
        for row in report.rows:
            n += 1
            key = _key(row)
            seen.add(key)
            other = again.get(key)
            k += bool(
                other is not None
                and other.baseline_value == row.baseline_value
                and other.candidate_value == row.candidate_value
                and other.n_items == row.n_items
                and (other.counts or None) == (row.counts or None)
            )
        n += len(set(again) - seen)
    return _metric("parity_row_agreement", k, n, note="target 1.0")


def score_disclosure_lint_pass(reports: Sequence[ParityReport]) -> MetricResult:
    def clean(text: str) -> bool:
        low = text.lower()
        return not any(re.search(rf"\b{re.escape(w)}\b", low) for w in _FORBIDDEN)

    k = sum(clean(r.disclosure_text) for r in reports)
    return _metric("disclosure_lint_pass", k, len(reports), note="target 1.0")


register_scorer(SPECIALIST_ID, deployment_scorer)
