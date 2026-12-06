"""Parity flags (DOC3-private_deployment §P.3.8 "Flags", PD-20). Values come from
`config/rulepacks/deployment.yaml` (`parity.*`, each with its basis); none is set in code.

- `per_field_accuracy` (any field type): delta below `parity.review_accuracy_delta` -> `review`,
  gap `accuracy_below_tolerance`.
- `abstention_rate_answerable`: delta above `parity.review_abstention_delta` -> `review`, gap
  `abstention_above_tolerance` (abstaining on unanswerable cases is correct: no flag).
- `dangerous_error_rate`: rule `parity.dangerous_rule` ("candidate<=baseline") on the counts of
  the same items; candidate count above baseline -> `blocking`, gap `dangerous_error_excess`,
  `pd20_fired`. Missing counts fail closed (fired).
- `unsupported_claim_rate`: must be 0 on both sides (shell invariant); non-zero -> `blocking`
  row. DOC3 defines no `gap_kind` for it, so it is a blocking `parity_metric`, not a gap. A side
  with no claim measured (null value) is flagged `review`: the invariant was not checked there.
A flagged cell whose value is missing on one side is flagged (a missing value never passes).
Nothing is blocked automatically: the report flags, a person decides (PD-9).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Final, Literal

from amber.core.contract.tasks.deployment import ParityRow
from amber.deployment.compare.align import ItemRightRule
from amber.deployment.config import DeploymentRulePack

__all__ = [
    "DANGEROUS_RULE",
    "Flags",
    "Gap",
    "GapKind",
    "ParityRules",
    "evaluate_flags",
    "parity_rules",
]

DANGEROUS_RULE: Final = "candidate<=baseline"
GapKind = Literal[
    "accuracy_below_tolerance",
    "abstention_above_tolerance",
    "dangerous_error_excess",
    "agreement_low",
]


@dataclass(frozen=True)
class ParityRules:
    item_right: ItemRightRule
    dangerous_any_repeat: bool
    accuracy_delta: Decimal
    abstention_delta: Decimal
    dangerous_rule: str
    min_repeats: int


def parity_rules(rulepack: DeploymentRulePack) -> ParityRules:
    item_rule = str(rulepack["parity.item_right"])
    if item_rule not in ("majority", "all"):
        raise ValueError("parity.item_right must be 'majority' or 'all'")
    rule = str(rulepack["parity.dangerous_rule"])
    if rule != DANGEROUS_RULE:
        raise ValueError(f"parity.dangerous_rule {rule!r} is not supported")
    min_repeats = int(rulepack["parity.min_repeats"])
    if min_repeats < 1:
        raise ValueError("parity.min_repeats must be >= 1")
    return ParityRules(
        item_right=item_rule,
        dangerous_any_repeat=bool(rulepack["parity.dangerous_any_repeat"]),
        accuracy_delta=Decimal(str(rulepack["parity.review_accuracy_delta"])),
        abstention_delta=Decimal(str(rulepack["parity.review_abstention_delta"])),
        dangerous_rule=rule,
        min_repeats=min_repeats,
    )


@dataclass(frozen=True)
class Gap:
    index: int
    """Index of the flagged row in `Flags.rows`."""
    gap_kind: GapKind
    pd20_fired: bool


@dataclass(frozen=True)
class Flags:
    rows: list[ParityRow]
    gaps: list[Gap]
    pd20_specialists: list[str]


def _one_side_missing(row: ParityRow) -> bool:
    return (row.baseline_value is None) != (row.candidate_value is None)


def evaluate_flags(rows: Sequence[ParityRow], rules: ParityRules) -> Flags:
    out: list[ParityRow] = []
    gaps: list[Gap] = []
    pd20: set[str] = set()
    for row in rows:
        update: dict[str, object] = {}
        if row.metric == "per_field_accuracy":
            update["tolerance"] = rules.accuracy_delta
            if _one_side_missing(row) or (
                row.delta is not None and row.delta < rules.accuracy_delta
            ):
                update["flag"] = "review"
                gaps.append(Gap(len(out), "accuracy_below_tolerance", False))
        elif row.metric == "abstention_rate_answerable":
            update["tolerance"] = rules.abstention_delta
            if _one_side_missing(row) or (
                row.delta is not None and row.delta > rules.abstention_delta
            ):
                update["flag"] = "review"
                gaps.append(Gap(len(out), "abstention_above_tolerance", False))
        elif row.metric == "dangerous_error_rate":
            update["tolerance"] = rules.dangerous_rule
            counts = row.counts or {}
            base_n, cand_n = counts.get("baseline"), counts.get("candidate")
            if base_n is None or cand_n is None or cand_n > base_n:
                update["flag"] = "blocking"
                gaps.append(Gap(len(out), "dangerous_error_excess", True))
                pd20.add(row.specialist)
        elif row.metric == "unsupported_claim_rate":
            update["tolerance"] = Decimal(0)
            values = (row.baseline_value, row.candidate_value)
            if any(v is not None and v != 0 for v in values):
                update["flag"] = "blocking"
            elif any(v is None for v in values):
                update["flag"] = "review"
        out.append(row.model_copy(update=update) if update else row)
    return Flags(out, gaps, sorted(pd20))
