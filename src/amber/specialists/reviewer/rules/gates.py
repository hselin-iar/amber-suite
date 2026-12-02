"""Code-lane gates before any model call: RC-1, RC-9, RC-16, E2, E24 (§P.3.4, §P.6) — pure."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from amber.core.contract.tasks.reviewer import InconclusiveReason, MissingEvidenceReason
from amber.specialists.reviewer.models import TargetView

__all__ = [
    "RC9_ACTION_KEYS",
    "check_evidence",
    "check_target",
    "gate_reason",
    "inconclusive_reason",
    "is_reviewer_finding",
    "missing_evidence_reason",
    "needs_two_specialists",
    "reject_action",
    "specialists_seen",
]

RC9_ACTION_KEYS: frozenset[str] = frozenset(
    {"rewrite", "recompute", "decide", "approve", "verdict", "replacement_value", "price_view"}
)
"""Task keys that ask the reviewer to act instead of flag (RC-9 -> SCHEMA_INVALID)."""


def missing_evidence_reason(
    evidence_ids: int, unversioned_documents: int
) -> MissingEvidenceReason | None:
    if evidence_ids == 0:
        return "no_evidence_ids"
    if unversioned_documents > 0:
        return "no_version_hash"
    return None


def check_evidence(t: TargetView) -> MissingEvidenceReason | None:
    """RC-1: no evidence ids, or a cited document evidence without a version hash."""
    unversioned = sum(
        1 for e in t.evidence if e.document_id is not None and not e.document_version_hash
    )
    return missing_evidence_reason(len(t.evidence_ids), unversioned)


def inconclusive_reason(freshness: str, unverified: int) -> InconclusiveReason | None:
    if freshness != "fresh":
        return "target_stale"
    if unverified > 0:
        return "target_unverified"
    return None


def check_target(t: TargetView) -> InconclusiveReason | None:
    """RC-16 on a readable target: stale/superseded, or a cited evidence not verified."""
    return inconclusive_reason(t.freshness, sum(1 for e in t.evidence if not e.verified))


def gate_reason(params: Mapping[str, Any]) -> str:
    """Recompute a gate outcome from its recorded inputs (the `rv.gate.v1` calc)."""
    if params.get("rule_id") == "RC-1":
        return str(
            missing_evidence_reason(
                int(params["evidence_ids"]), int(params.get("unversioned_documents", 0))
            )
        )
    if params.get("rule_id") == "RC-16":
        return str(inconclusive_reason(str(params["freshness"]), int(params.get("unverified", 0))))
    raise ValueError(f"unknown gate {params.get('rule_id')!r}")


def reject_action(raw_task: Mapping[str, Any]) -> str | None:
    """RC-9: the first key that asks to rewrite, recompute, decide or approve."""
    return next((k for k in sorted(raw_task) if k in RC9_ACTION_KEYS), None)


def is_reviewer_finding(t: TargetView) -> bool:
    """E2: a reviewer finding is never a target (keeps the reviewer a leaf)."""
    return t.specialist_id == "reviewer_challenger"


def specialists_seen(views: Iterable[TargetView]) -> set[str]:
    return {v.specialist_id for v in views if v.specialist_id is not None}


def needs_two_specialists(views: Sequence[TargetView]) -> bool:
    """E24: `check_consistency` compares findings of at least two specialists."""
    return len(specialists_seen(views)) >= 2
