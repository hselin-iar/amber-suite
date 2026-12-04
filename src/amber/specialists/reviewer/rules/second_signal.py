"""RC-19 and RC-20: the optional checker as a second signal on `source_support` (§P.3.4) — pure.

The checker never creates `source_mismatch` nor changes another finding's severity: a
disagreement routes the target to a person as `reviewer_disagreement`, with both labels shown,
at the rule-pack severity `severity.reviewer_disagreement_rc19` (DOC3 D-6, default blocking).
"""

from __future__ import annotations

from collections.abc import Sequence

from amber.core.contract.tasks.reviewer import CheckerLabel

__all__ = ["combine", "disagrees", "skip_reason"]


def skip_reason(
    sentences: Sequence[str] | None,
    *,
    table_only: bool,
    span_tokens: int,
    max_span_tokens: int | None,
) -> str | None:
    """RC-20: why the checker is not asked, or None. `max_span_tokens` None: no length limit
    is signed yet (`no_public_default`), so length never skips."""
    if table_only:
        return "table_only"
    if not sentences:
        return "not_atomizable"
    if max_span_tokens is not None and span_tokens > max_span_tokens:
        return "span_over_limit"
    return None


def combine(labels: Sequence[CheckerLabel]) -> CheckerLabel:
    """Every atomized sentence must be supported; any `n/a` leaves the signal `n/a`."""
    if not labels or "n/a" in labels:
        return "n/a"
    return "supported" if all(lab == "supported" for lab in labels) else "unsupported"


def disagrees(verdict: str, label: CheckerLabel) -> bool:
    """RC-19: the checker's label differs from the reviewer's verdict (`n/a` never does)."""
    if label == "n/a" or verdict == "cannot_assess":
        return False
    return (verdict == "supported") != (label == "supported")
