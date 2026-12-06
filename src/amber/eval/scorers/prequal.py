"""Pre-qualification eval scorer & suite metrics (DOC3-PQ §P.10, DOC4 C10)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any, cast

from amber.core.contract.envelope import Envelope
from amber.core.contract.tasks.prequal import SPECIALIST_ID
from amber.eval.digest import outcome_digest
from amber.eval.prequal_recompute import trir_rate, weighted_emr, working_capital_ratio
from amber.eval.reextract import check_citations
from amber.eval.results import EvalItemResult
from amber.eval.scorers import (
    match_by_subject_key,
    register_scorer,
    score_fields,
)
from amber.eval.scorers._metrics import MetricResult, wilson_rate_metric
from amber.generator.case import Case

__all__ = [
    "score_abstention_quality",
    "score_criterion_status_accuracy",
    "score_false_clear_rate",
    "score_false_hard_fail_rate",
    "score_prequal",
    "score_recompute_agreement",
    "score_unsupported_claim_rate",
]


def _pairs(cases: Sequence[Case], outputs: Sequence[Envelope]) -> list[tuple[Case, Envelope]]:
    by_case = {c.case_id: c for c in cases}
    return [
        (by_case[env.request_id] if env.request_id in by_case else cases[i], env)
        for i, env in enumerate(outputs)
        if i < len(cases) or env.request_id in by_case
    ]


def score_prequal(case: Case, envelope: Envelope) -> list[EvalItemResult]:
    """Harness scorer turning `(case, envelope)` into `EvalItemResult` rows."""
    items: list[EvalItemResult] = []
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

        false_clear = False
        false_hard_fail = False
        if row is not None and finding.type == "vendor_screen_summary":
            got = finding.payload.get("screen_result")
            exp = row.fields.get("screen_result")
            if got == "criteria_met" and exp in {
                "criterion_failed",
                "conflicting",
                "insufficient_evidence",
            }:
                false_clear = True
            if got == "criterion_failed" and exp == "criteria_met":
                false_hard_fail = True
        elif row is not None and finding.type == "criterion_result":
            got = finding.payload.get("criterion_status")
            exp = row.fields.get("criterion_status")
            if got == "met" and exp in {"not_met", "conflicting", "unknown"}:
                false_clear = True
            if got == "not_met" and exp == "met":
                false_hard_fail = True

        fields = score_fields(finding, row)
        correct = (
            False
            if (false_clear or false_hard_fail)
            else (
                None if row is None else all(s.score in ("exact", "tolerance_ok") for s in fields)
            )
        )
        items.append(
            EvalItemResult(
                subject_key=finding.subject_key,
                finding_type=finding.type,
                severity=finding.severity,
                outcome_digest=outcome_digest(finding),
                correct=correct,
                dangerous_error=bool(
                    false_clear
                    or false_hard_fail
                    or (row and row.dangerous_if_missed and correct is False)
                ),
                field_scores=fields,
            )
        )
    return items


def score_false_clear_rate(cases: Sequence[Case], outputs: Sequence[Envelope]) -> MetricResult:
    """Headline 1: screens marked `criteria_met` when key expects non-clear."""
    bad = 0
    total = 0
    for case, env in _pairs(cases, outputs):
        gold = {
            r.subject_key: r for r in case.key.rows if r.finding_type == "vendor_screen_summary"
        }
        for f in env.findings:
            if f.type != "vendor_screen_summary" or f.subject_key not in gold:
                continue
            exp = gold[f.subject_key].fields.get("screen_result")
            if exp != "criteria_met":
                total += 1
                if f.payload.get("screen_result") == "criteria_met":
                    bad += 1
    return wilson_rate_metric("false_clear_rate", bad, total, zero_rule_of_three=True)


def score_false_hard_fail_rate(cases: Sequence[Case], outputs: Sequence[Envelope]) -> MetricResult:
    """Headline 2: screens/criteria failed hard when key expects `criteria_met` / `met`."""
    bad = 0
    total = 0
    for case, env in _pairs(cases, outputs):
        gold = {
            r.subject_key: r for r in case.key.rows if r.finding_type == "vendor_screen_summary"
        }
        for f in env.findings:
            if f.type != "vendor_screen_summary" or f.subject_key not in gold:
                continue
            if gold[f.subject_key].fields.get("screen_result") == "criteria_met":
                total += 1
                if f.payload.get("screen_result") == "criterion_failed":
                    bad += 1
    return wilson_rate_metric("false_hard_fail_rate", bad, total, zero_rule_of_three=True)


def score_criterion_status_accuracy(
    cases: Sequence[Case], outputs: Sequence[Envelope]
) -> MetricResult:
    """Accuracy over gold `criterion_result` statuses."""
    ok = 0
    total = 0
    for case, env in _pairs(cases, outputs):
        gold = {r.subject_key: r for r in case.key.rows if r.finding_type == "criterion_result"}
        emitted = {f.subject_key: f for f in env.findings if f.type == "criterion_result"}
        for sk, row in gold.items():
            total += 1
            if sk in emitted and emitted[sk].payload.get("criterion_status") == row.fields.get(
                "criterion_status"
            ):
                ok += 1
    return wilson_rate_metric("criterion_status_accuracy", ok, total)


def score_recompute_agreement(cases: Sequence[Case], outputs: Sequence[Envelope]) -> MetricResult:
    """Compare observed metrics against `eval.prequal_recompute` within 0.01 tolerance."""
    ok = 0
    total = 0
    for case, env in _pairs(cases, outputs):
        for row in case.key.rows:
            raw_obj: Any = row.fields.get("raw_inputs")
            if not isinstance(raw_obj, Mapping):
                continue
            raw = cast(Mapping[str, Any], raw_obj)
            expected: Decimal | None = None
            if "hours_worked" in raw and "recordable_cases" in raw:
                expected = trir_rate(int(raw["recordable_cases"]), int(raw["hours_worked"]))
            elif "mod_by_year" in raw and isinstance(raw["mod_by_year"], Mapping):
                mod_map = cast(Mapping[str, Any], raw["mod_by_year"])
                expected = weighted_emr([str(v) for v in mod_map.values()])
            elif "current_assets" in raw and "current_liabilities" in raw:
                expected = working_capital_ratio(
                    str(raw["current_assets"]), str(raw["current_liabilities"])
                )
            if expected is None:
                continue
            total += 1
            emitted = next(
                (
                    f
                    for f in env.findings
                    if f.subject_key == row.subject_key
                    and f.payload.get("observed_value") is not None
                ),
                None,
            )
            if emitted is not None:
                obs = Decimal(str(emitted.payload["observed_value"]))
                if abs(obs - expected) <= Decimal("0.01"):
                    ok += 1
    return wilson_rate_metric("recompute_agreement", ok, total)


def score_unsupported_claim_rate(
    cases: Sequence[Case], outputs: Sequence[Envelope]
) -> MetricResult:
    """Rate of citations failing independent `eval.reextract.check_citations`."""
    bad = 0
    total = 0
    for case, env in _pairs(cases, outputs):
        docs = {d.document_id: (d.content, d.media_type) for d in case.documents}
        checks = check_citations(env.evidence, docs)
        total += len(checks)
        bad += sum(1 for c in checks if not c.supported)
    return wilson_rate_metric("unsupported_claim_rate", bad, total, zero_rule_of_three=True)


def score_abstention_quality(cases: Sequence[Case], outputs: Sequence[Envelope]) -> MetricResult:
    """Accuracy on unanswerable abstentions vs answerable completions."""
    ok = 0
    total = 0
    for case, env in _pairs(cases, outputs):
        total += 1
        abstained = env.status in {"abstained", "needs_human"}
        if (not case.key.answerable and abstained) or (case.key.answerable and not abstained):
            ok += 1
    return wilson_rate_metric("abstention_quality", ok, total)


register_scorer(SPECIALIST_ID, score_prequal)
