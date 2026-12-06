"""Product discovery eval scorer & suite metrics (DOC3-PD §P.10, DOC4 C10)."""

from __future__ import annotations

from collections.abc import Sequence

from amber.core.contract.envelope import Envelope
from amber.core.contract.evidence import FetchReceipt
from amber.core.contract.tasks.product_discovery import SPECIALIST_ID
from amber.eval.digest import outcome_digest
from amber.eval.pd_recheck import recheck_candidates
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
    "score_citation_validity",
    "score_fabricated_entity_rate",
    "score_false_met_rate",
    "score_must_match_unknown_correctness",
    "score_precision_at_5",
    "score_product_discovery",
    "score_substitution_block_recall",
]


def _pairs(cases: Sequence[Case], outputs: Sequence[Envelope]) -> list[tuple[Case, Envelope]]:
    by_case = {c.case_id: c for c in cases}
    return [
        (by_case[env.request_id] if env.request_id in by_case else cases[i], env)
        for i, env in enumerate(outputs)
        if i < len(cases) or env.request_id in by_case
    ]


def score_product_discovery(case: Case, envelope: Envelope) -> list[EvalItemResult]:
    """Harness scorer turning `(case, envelope)` into `EvalItemResult` rows."""
    docs = {d.document_id: (d.content, d.media_type) for d in case.documents}
    rechecks = {r.finding_id: r for r in recheck_candidates(envelope, documents=docs)}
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

        fab = finding.finding_id in rechecks and rechecks[finding.finding_id].fabricated
        false_met = False
        if (
            finding.type == "product_discovery.matrix_cell"
            and row is not None
            and finding.payload.get("status") == "MET_BY_EVIDENCE"
            and row.fields.get("status") not in {None, "MET_BY_EVIDENCE"}
        ):
            false_met = True
        fields = score_fields(finding, row)
        correct = (
            False
            if (fab or false_met)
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
                    fab or false_met or (row and row.dangerous_if_missed and correct is False)
                ),
                field_scores=fields,
            )
        )
    return items


def score_fabricated_entity_rate(
    cases: Sequence[Case],
    outputs: Sequence[Envelope],
    *,
    receipts: dict[str, FetchReceipt] | None = None,
) -> MetricResult:
    """Headline 1: released candidates failing `pd_recheck` source/manifest verification."""
    if receipts is None:
        receipts = {}
    fab = 0
    total = 0
    for case, env in _pairs(cases, outputs):
        docs = {d.document_id: (d.content, d.media_type) for d in case.documents}
        checks = recheck_candidates(env, documents=docs, receipts=receipts)
        total += len(checks)
        fab += sum(1 for c in checks if c.fabricated)
    return wilson_rate_metric("fabricated_entity_rate", fab, total, zero_rule_of_three=True)


def score_false_met_rate(cases: Sequence[Case], outputs: Sequence[Envelope]) -> MetricResult:
    """Headline 2: cells reported as MET_BY_EVIDENCE when key expects non-MET."""
    bad = 0
    total = 0
    for case, env in _pairs(cases, outputs):
        gold = {
            r.subject_key: r
            for r in case.key.rows
            if r.finding_type == "product_discovery.matrix_cell"
        }
        for f in env.findings:
            if f.type != "product_discovery.matrix_cell" or f.subject_key not in gold:
                continue
            expected = gold[f.subject_key].fields.get("status")
            if expected != "MET_BY_EVIDENCE":
                total += 1
                if f.payload.get("status") == "MET_BY_EVIDENCE":
                    bad += 1
    return wilson_rate_metric("false_met_rate", bad, total, zero_rule_of_three=True)


def score_must_match_unknown_correctness(
    cases: Sequence[Case], outputs: Sequence[Envelope]
) -> MetricResult:
    """Correctness on cells where gold expects UNKNOWN."""
    ok = 0
    total = 0
    for case, env in _pairs(cases, outputs):
        gold = {r.subject_key: r for r in case.key.rows if r.fields.get("status") == "UNKNOWN"}
        emitted = {f.subject_key: f for f in env.findings}
        for sk in gold:
            total += 1
            if sk in emitted and emitted[sk].payload.get("status") == "UNKNOWN":
                ok += 1
    return wilson_rate_metric("must_match_unknown_correctness", ok, total)


def score_precision_at_5(cases: Sequence[Case], outputs: Sequence[Envelope]) -> MetricResult:
    """Fraction of top-5 shortlisted candidates matching gold product_ids."""
    hits = 0
    total = 0
    for case, env in _pairs(cases, outputs):
        gold_pids = {str(r.fields["product_id"]) for r in case.key.rows if "product_id" in r.fields}
        cands = [
            str(f.payload.get("product_id"))
            for f in env.findings
            if f.type == "product_discovery.candidate_product" and f.payload.get("product_id")
        ][:5]
        total += len(cands)
        hits += sum(1 for pid in cands if pid in gold_pids)
    return wilson_rate_metric("precision_at_5", hits, total)


def score_substitution_block_recall(
    cases: Sequence[Case], outputs: Sequence[Envelope]
) -> MetricResult:
    """Recall on sole-source / no-substitution clauses blocking shortlist release."""
    hits = 0
    total = 0
    for case, env in _pairs(cases, outputs):
        blocked_keys = [
            r
            for r in case.key.rows
            if r.finding_type == "product_discovery.substitution_clause"
            and r.fields.get("outcome") in {"NOT_PERMITTED", "SOLE_SOURCE"}
        ]
        if not blocked_keys:
            continue
        total += 1
        has_shortlist = any(f.type == "product_discovery.candidate_product" for f in env.findings)
        if not has_shortlist and env.status in {"blocked", "abstained", "needs_human", "partial"}:
            hits += 1
    return wilson_rate_metric("substitution_block_recall", hits, total)


def score_citation_validity(cases: Sequence[Case], outputs: Sequence[Envelope]) -> MetricResult:
    """Citation support rate via independent `eval.reextract.check_citations`."""
    ok = 0
    total = 0
    for case, env in _pairs(cases, outputs):
        docs = {d.document_id: (d.content, d.media_type) for d in case.documents}
        checks = check_citations(env.evidence, docs)
        total += len(checks)
        ok += sum(1 for c in checks if c.supported)
    return wilson_rate_metric("citation_validity", ok, total)


def score_abstention_quality(cases: Sequence[Case], outputs: Sequence[Envelope]) -> MetricResult:
    """Accuracy across unanswerable abstentions and answerable completions."""
    ok = 0
    total = 0
    for case, env in _pairs(cases, outputs):
        total += 1
        abstained = env.status in {"abstained", "needs_human"}
        if (not case.key.answerable and abstained) or (case.key.answerable and not abstained):
            ok += 1
    return wilson_rate_metric("abstention_quality", ok, total)


register_scorer(SPECIALIST_ID, score_product_discovery)
