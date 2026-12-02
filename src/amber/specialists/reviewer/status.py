"""`decide_envelope_status` (§P.3.9) — pure. `error` is raised and mapped at the boundary."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from amber.core.contract.finding import Finding
from amber.specialists.reviewer.ids import OUTCOME_TYPES

__all__ = ["RunStatus", "decide_envelope_status"]

RunStatus = Literal["complete", "partial", "abstained", "needs_human", "blocked"]

_REFUSED = frozenset({"missing_evidence", "review_inconclusive"})


def decide_envelope_status(
    findings: Sequence[Finding],
    *,
    gate_blocked: bool = False,
    budget_cut: bool = False,
    needs_human_rule: bool = False,
) -> RunStatus:
    """blocked > needs_human (a blocking flag, RC-7, RC-18) > partial (budget/time cut) >
    abstained (no outcome, or every outcome refused/inconclusive) > complete."""
    if gate_blocked:
        return "blocked"
    if needs_human_rule or any(f.severity == "blocking" for f in findings):
        return "needs_human"
    if budget_cut:
        return "partial"
    outcomes = [f for f in findings if f.type in OUTCOME_TYPES]
    if not outcomes or all(f.type in _REFUSED for f in outcomes):
        return "abstained"
    return "complete"
