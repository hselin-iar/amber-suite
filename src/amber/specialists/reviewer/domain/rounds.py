"""`round_state` (§P.3.2, RC-6) over stored ReviewLink rows — pure."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from amber.specialists.reviewer.models import ReviewLinkRow

__all__ = ["RoundState", "round_state"]

_CLEAR = frozenset({"supported"})


@dataclass(frozen=True)
class RoundState:
    round_no: int
    """The round this review would be."""
    flagged_before: bool
    escalate: bool
    """Flagged in every earlier round and the next round would pass `rounds_max` (RC-6)."""


def round_state(links: Sequence[ReviewLinkRow], check_kind: str, *, rounds_max: int) -> RoundState:
    """Links of one target_subject_key; only those of `check_kind` count."""
    mine = [link for link in links if link.check_kind == check_kind]
    done = sorted({link.round_no for link in mine})
    flagged_rounds = {link.round_no for link in mine if link.verdict not in _CLEAR}
    next_round = (done[-1] + 1) if done else 1
    flagged_before = bool(flagged_rounds)
    escalate = next_round > rounds_max and set(done) <= flagged_rounds and bool(done)
    return RoundState(round_no=next_round, flagged_before=flagged_before, escalate=escalate)
