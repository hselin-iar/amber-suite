"""Code-lane gates before any model call: RC-1, RC-9, RC-14, RC-16, E2, E24 (§P.3.4, §P.6) —
pure."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from amber.core.contract.finding import Finding
from amber.core.contract.tasks.reviewer import (
    Heterogeneity,
    InconclusiveReason,
    MissingEvidenceReason,
)
from amber.specialists.reviewer.models import TargetView
from amber.specialists.reviewer.rules import abstain
from amber.specialists.reviewer.rules.equivalence import check_both_sides

if TYPE_CHECKING:
    from amber.specialists.reviewer.repo import CachedReview

__all__ = [
    "RC9_ACTION_KEYS",
    "cache_lookup",
    "cache_miss_reason",
    "check_evidence",
    "check_target",
    "gate_reason",
    "inconclusive_reason",
    "is_reviewer_finding",
    "missing_evidence_reason",
    "model_abstain_reason",
    "needs_two_specialists",
    "reject_action",
    "specialists_seen",
]

RC9_ACTION_KEYS: frozenset[str] = frozenset(
    {"rewrite", "recompute", "decide", "approve", "verdict", "replacement_value", "price_view"}
)
"""Task keys that ask the reviewer to act instead of flag (RC-9 -> SCHEMA_INVALID)."""


def missing_evidence_reason(
    evidence_ids: int, unversioned_documents: int, readable_spans: int | None = None
) -> MissingEvidenceReason | None:
    """`readable_spans` (model lane only): None = not checked; 0 = no cited quote can be read."""
    if evidence_ids == 0:
        return "no_evidence_ids"
    if unversioned_documents > 0:
        return "no_version_hash"
    if readable_spans == 0:
        return "cited_evidence_unavailable"
    return None


def model_abstain_reason(
    *,
    submitted: bool,
    verdict: str | None,
    minted: int,
    budget_cut: bool,
    format_failed: bool,
    second_wanted: bool = False,
    second_verdict: str | None = None,
    second_cut: bool = False,
) -> InconclusiveReason | None:
    """RC-17 (`rules.abstain.on_quote_or_trials`), kept here for `gate_reason`'s recompute."""
    return abstain.on_quote_or_trials(
        submitted=submitted,
        verdict=verdict,
        minted=minted,
        budget_cut=budget_cut,
        format_failed=format_failed,
        second_wanted=second_wanted,
        second_verdict=second_verdict,
        second_cut=second_cut,
    )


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
    rule = params.get("rule_id")
    if rule == "RC-1":
        readable = params.get("readable_spans")
        return str(
            missing_evidence_reason(
                int(params["evidence_ids"]),
                int(params.get("unversioned_documents", 0)),
                None if readable is None else int(readable),
            )
        )
    if rule == "RC-17":
        return str(
            model_abstain_reason(
                submitted=bool(params["submitted"]),
                verdict=params.get("verdict"),
                minted=int(params["minted"]),
                budget_cut=bool(params["budget_cut"]),
                format_failed=bool(params["format_failed"]),
                second_wanted=bool(params.get("second_wanted", False)),
                second_verdict=params.get("second_verdict"),
                second_cut=bool(params.get("second_cut", False)),
            )
        )
    if rule == "RC-4":
        return str(
            check_both_sides(
                left_cited=bool(params["left_cited"]), right_cited=bool(params["right_cited"])
            )
        )
    if rule == "RC-12":
        hit = re.search(str(params["regex"]), str(params["text"]), flags=re.IGNORECASE)
        return str(params["pattern_id"]) if hit else "no_match"
    if rule == "RC-16":
        return str(inconclusive_reason(str(params["freshness"]), int(params.get("unverified", 0))))
    raise ValueError(f"unknown gate {rule!r}")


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


def cache_miss_reason(
    cached: CachedReview | None,
    readable: Mapping[str, Finding],
    *,
    heterogeneity: Heterogeneity,
) -> str | None:
    """RC-14 (D3): why the stored review of an identical request cannot be served, or None.
    `readable` holds the cached review findings the run could read back (with their evidence)."""
    if cached is None:
        return "no stored review"
    if len(cached.review_finding_ids) > 1:
        # a key is one (target, check kind), which has exactly one outcome (§P.2.5)
        return f"{len(cached.review_finding_ids)} stored outcomes for one key"
    missing = [f for f in cached.review_finding_ids if f not in readable]
    if missing:
        return f"stored finding not readable: {', '.join(missing)}"
    types = {readable[f].type.rpartition(".")[2] for f in cached.review_finding_ids}
    if "review_inconclusive" in types:
        return "stored review is inconclusive"
    if any(link.heterogeneity != heterogeneity for link in cached.links):
        return f"heterogeneity changed (now {heterogeneity})"
    return None


def cache_lookup(
    cached: CachedReview | None,
    readable: Mapping[str, Finding],
    *,
    heterogeneity: Heterogeneity,
) -> list[Finding] | None:
    """RC-14: the stored findings to serve (in `review_finding_ids` order), or None = miss."""
    if cache_miss_reason(cached, readable, heterogeneity=heterogeneity) is not None:
        return None
    assert cached is not None
    return [readable[f] for f in cached.review_finding_ids]
