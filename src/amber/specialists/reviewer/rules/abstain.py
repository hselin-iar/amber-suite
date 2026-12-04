"""RC-17: when a model item releases no verdict (§P.3.4, §P.6) — pure.

A verdict is released only with at least one of the reviewer's own quotes that passed V1-V2
(E15), and, for a negative first verdict or a blocking target, only when the second trial maps
to the same verdict (E17). There is no third trial (E20).

RC-18: a model item whose model was unavailable after the gateway's retry (its unit, or its
second trial) releases no verdict either; the target goes to a person (§P.3.4, §P.6).
"""

from __future__ import annotations

from amber.core.contract.tasks.reviewer import InconclusiveReason

__all__ = ["NEGATIVE", "needs_second_trial", "on_model_unavailable", "on_quote_or_trials"]

NEGATIVE = frozenset({"not_supported", "partial", "inconsistent"})


def needs_second_trial(verdict: str | None, *, target_blocking: bool, trials_negative: int) -> bool:
    """A second trial for a negative first verdict or a blocking target (`trials.negative`)."""
    if trials_negative < 2 or verdict is None or verdict == "cannot_assess":
        return False
    return verdict in NEGATIVE or target_blocking


def on_quote_or_trials(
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
    """Why the item releases no verdict, or None. `second_*`: the RC-17 second trial."""
    if format_failed:
        return "cannot_assess"
    if not submitted:
        return "budget_exhausted" if budget_cut else "cannot_assess"
    if minted == 0:
        return "own_quote_failed_v2"
    if verdict == "cannot_assess":
        return "cannot_assess"
    if second_wanted:
        if second_cut:
            return "budget_exhausted"
        if second_verdict is None:
            return "cannot_assess"
        if second_verdict != verdict:
            return "trials_disagree"
    return None


def on_model_unavailable(
    *, first_unavailable: bool, second_unavailable: bool = False
) -> InconclusiveReason | None:
    """RC-18: `model_unavailable` when the item's trial 1 or trial 2 call found no model."""
    return "model_unavailable" if first_unavailable or second_unavailable else None
