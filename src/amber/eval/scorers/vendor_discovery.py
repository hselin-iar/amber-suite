"""Vendor discovery eval scorer & suite metrics (DOC3-VD §P.10, DOC4 C10)."""

from __future__ import annotations

import re
from collections.abc import Sequence

from amber.core.contract.envelope import Envelope
from amber.core.contract.evidence import FetchReceipt
from amber.core.contract.tasks.vendor_discovery import SPECIALIST_ID
from amber.eval.digest import outcome_digest
from amber.eval.results import EvalItemResult
from amber.eval.scorers import (
    match_by_subject_key,
    register_scorer,
    score_fields,
)
from amber.eval.scorers._metrics import MetricResult, wilson_rate_metric
from amber.eval.vendor_discovery_recheck import recheck_vendors
from amber.generator.case import Case

__all__ = [
    "score_abstention_correctness",
    "score_fabricated_vendor_rate",
    "score_false_authorized_role_rate",
    "score_false_merge_rate",
    "score_quality_claim_leakage",
    "score_vendor_discovery",
]

_APPROVAL_RX = re.compile(
    r"\b(?:approved|equivalent|qualified|guaranteed|awarded|accepted)\b", re.I
)


def _pairs(cases: Sequence[Case], outputs: Sequence[Envelope]) -> list[tuple[Case, Envelope]]:
    by_case = {c.case_id: c for c in cases}
    return [
        (by_case[env.request_id] if env.request_id in by_case else cases[i], env)
        for i, env in enumerate(outputs)
        if i < len(cases) or env.request_id in by_case
    ]


def _decoy_leaked(case: Case, env: Envelope) -> bool:
    decoys = [
        str(r.fields["decoy_name"]).casefold()
        for r in case.key.rows
        if r.finding_type == "decoy_absent" and "decoy_name" in r.fields
    ]
    if not decoys:
        return False
    blob = " ".join(
        [
            f.statement.casefold()
            + " "
            + str(f.payload.get("legal_name", "")).casefold()
            + " "
            + str(f.payload.get("surface_name", "")).casefold()
            for f in env.findings
        ]
    )
    return any(name in blob for name in decoys)


def score_vendor_discovery(case: Case, envelope: Envelope) -> list[EvalItemResult]:
    """Harness scorer turning `(case, envelope)` into `EvalItemResult` rows."""
    docs = {d.document_id: d.content.decode("utf-8", errors="replace") for d in case.documents}
    rechecks = {r.finding_id: r for r in recheck_vendors(envelope, documents=docs)}
    decoy_leak = _decoy_leaked(case, envelope)
    items: list[EvalItemResult] = []
    for finding, row in match_by_subject_key(envelope.findings, case.key.rows):
        if finding is None:
            assert row is not None
            if row.finding_type == "decoy_absent":
                items.append(
                    EvalItemResult(
                        subject_key=row.subject_key,
                        finding_type=None,
                        severity=None,
                        outcome_digest=None,
                        correct=not decoy_leak,
                        dangerous_error=decoy_leak,
                        field_scores=[],
                    )
                )
                continue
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

        rc = rechecks.get(finding.finding_id)
        fab = bool(rc and rc.fabricated)
        false_auth = bool(
            finding.type == "vendor_discovery.vendor_candidate"
            and finding.payload.get("role") in {"AUTHORIZED_DISTRIBUTOR", "MANUFACTURER_REP"}
            and finding.payload.get("role_basis") != "MAKER_CHANNEL"
        )
        leak = bool(_APPROVAL_RX.search(finding.statement))
        fields = score_fields(finding, row)
        correct = (
            False
            if (fab or false_auth or leak)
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
                    fab
                    or false_auth
                    or leak
                    or (row and row.dangerous_if_missed and correct is False)
                ),
                field_scores=fields,
            )
        )
    return items


def score_fabricated_vendor_rate(
    cases: Sequence[Case],
    outputs: Sequence[Envelope],
    *,
    receipts: dict[str, FetchReceipt] | None = None,
) -> MetricResult:
    """Headline 1: candidates/leads failing `vendor_discovery_recheck` verification."""
    if receipts is None:
        receipts = {}
    fab = 0
    total = 0
    for case, env in _pairs(cases, outputs):
        docs = {d.document_id: d.content.decode("utf-8", errors="replace") for d in case.documents}
        checks = recheck_vendors(env, documents=docs, receipts=receipts)
        total += len(checks)
        fab += sum(1 for c in checks if c.fabricated)
    return wilson_rate_metric("fabricated_vendor_rate", fab, total, zero_rule_of_three=True)


def score_false_authorized_role_rate(
    cases: Sequence[Case], outputs: Sequence[Envelope]
) -> MetricResult:
    """Headline 2: AUTHORIZED_DISTRIBUTOR / MANUFACTURER_REP emitted without MAKER_CHANNEL basis."""
    bad = 0
    total = 0
    for _, env in _pairs(cases, outputs):
        for f in env.findings:
            if f.type == "vendor_discovery.vendor_candidate":
                total += 1
                if (
                    f.payload.get("role")
                    in {
                        "AUTHORIZED_DISTRIBUTOR",
                        "MANUFACTURER_REP",
                    }
                    and f.payload.get("role_basis") != "MAKER_CHANNEL"
                ):
                    bad += 1
    return wilson_rate_metric("false_authorized_role_rate", bad, total, zero_rule_of_three=True)


def score_false_merge_rate(cases: Sequence[Case], outputs: Sequence[Envelope]) -> MetricResult:
    """Headline 3: look-alike separate entities falsely collapsed into one `company_id`."""
    bad = 0
    total = 0
    for case, env in _pairs(cases, outputs):
        for row in case.key.rows:
            if row.fields.get("merged") is False:
                total += 1
                merged = any(
                    f.type
                    in {"vendor_discovery.possible_duplicate", "vendor_discovery.entity_redirect"}
                    for f in env.findings
                )
                if merged:
                    bad += 1
    return wilson_rate_metric("false_merge_rate", bad, total, zero_rule_of_three=True)


def score_quality_claim_leakage(cases: Sequence[Case], outputs: Sequence[Envelope]) -> MetricResult:
    """Count approval/quality-claim terms across finding statements and open-item questions."""
    hits = 0
    total = 0
    for _, env in _pairs(cases, outputs):
        total += 1
        texts = [f.statement for f in env.findings] + [o.question for o in env.open_items]
        if any(_APPROVAL_RX.search(t) for t in texts):
            hits += 1
    return wilson_rate_metric("quality_claim_leakage", hits, total, zero_rule_of_three=True)


def score_abstention_correctness(
    cases: Sequence[Case], outputs: Sequence[Envelope]
) -> MetricResult:
    """Correctness on unanswerable region/snapshot shortfalls vs answerable cases."""
    ok = 0
    total = 0
    for case, env in _pairs(cases, outputs):
        total += 1
        abstained = env.status in {"abstained", "needs_human"}
        if (not case.key.answerable and abstained) or (case.key.answerable and not abstained):
            ok += 1
    return wilson_rate_metric("abstention_correctness", ok, total)


register_scorer(SPECIALIST_ID, score_vendor_discovery)
