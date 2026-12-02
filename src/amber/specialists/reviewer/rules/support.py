"""RC-2: (check kind, verdict, answers, question) -> finding type (§P.3.2 `finding_type_for`)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from amber.core.contract.tasks.reviewer import (
    CheckKind,
    PairQuestion,
    ReviewFindingType,
    StatementAnswer,
    Verdict,
)

__all__ = ["finding_type_for"]

_NEGATIVE: frozenset[str] = frozenset({"not_supported", "partial", "inconsistent"})


def finding_type_for(
    kind: CheckKind,
    verdict: Verdict,
    answers: Mapping[str, StatementAnswer],
    question: PairQuestion | None = None,
    *,
    order_verdicts: Sequence[Verdict] = (),
) -> ReviewFindingType:
    """`order_verdicts` (pairwise): every trial verdict of both orders; a flip is any difference."""
    if verdict == "cannot_assess":
        return "review_inconclusive"
    if kind == "pairwise":
        if len(set(order_verdicts)) > 1:
            return "pairwise_order_flip"
        if verdict == "not_supported":
            return (
                "source_mismatch"
                if question == "left_better_supported"
                else "equivalence_unsupported"
            )
        return "no_challenge_raised"
    if verdict not in _NEGATIVE:
        return "no_challenge_raised"
    if kind == "source_support":
        if verdict == "partial":
            return "partial_support"
        return "polarity_mismatch" if answers.get("R-SS-3") == "FALSE" else "source_mismatch"
    if kind == "equivalence":
        return "equivalence_unsupported"
    if kind == "assumption":
        return "unsupported_assumption"
    if kind == "scope_creep":
        return "scope_creep"
    if kind == "memo_line":
        return "memo_status_mismatch"
    return "cross_specialist_inconsistency"
