"""Restrict review eligibility without upgrading any evidence assessment."""

from dataclasses import dataclass

from amber.core.contract.tasks.product_discovery import ClauseOutcome, ListedAs, PdFindingType

from ..domain.cells import CellResult, Requirement
from ..domain.clause import reconcile


@dataclass(frozen=True)
class RuleEffect:
    id: str
    finding_type: PdFindingType | None = None
    blocking: bool = False


def cell_effects(requirement: Requirement, cell: CellResult) -> tuple[RuleEffect, ...]:
    effects: list[RuleEffect] = []
    if requirement.must_match and cell.status in {"UNKNOWN", "CLAIMED_ONLY"}:
        effects.append(RuleEffect("A1-H4", blocking=True))
    if cell.status in {"CONFLICT_VALUE", "CONFLICT_CONDITION"}:
        effects.append(RuleEffect("A1-H5", "evidence_conflict", True))
    if requirement.kind == "certification" and cell.status == "CLAIMED_ONLY":
        effects.append(RuleEffect("A1-H6", "claim_only_certification"))
    if cell.status == "NEAR_MISS":
        effects.append(RuleEffect("A1-C1"))
    return tuple(effects)


def clause_effects(outcome: ClauseOutcome, keyword: ClauseOutcome | None) -> tuple[RuleEffect, ...]:
    restrictive = {"NOT_PERMITTED", "SOLE_SOURCE"}
    if outcome in restrictive and keyword in restrictive:
        return (RuleEffect("A1-H1", "substitution_clause", True),)
    if reconcile(outcome, keyword).disagree:
        return (RuleEffect("PD-C1", "substitution_clause", True),)
    return ()


def restrict_listing(listed_as: ListedAs, effects: tuple[RuleEffect, ...]) -> ListedAs:
    if any(effect.blocking for effect in effects):
        return "INSUFFICIENT_EVIDENCE"
    return listed_as
