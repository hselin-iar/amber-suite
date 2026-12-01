"""Apply discovery's terminal status precedence to run facts."""

from dataclasses import dataclass
from typing import Literal

from amber.core.contract import ErrorItem
from amber.core.contract.base import Status
from amber.core.contract.registries import ErrorCode


@dataclass(frozen=True)
class Outcome:
    gate_blocked: ErrorItem | None = None
    need_ambiguous: bool = False
    offline_missing: Literal["no_snapshot", "lacks_scope"] | None = None
    blocking_open_items: int = 0
    eligible_count: int = 0
    budget_exhausted: bool = False
    channels_unavailable: int = 0
    resolved_count: int = 0
    check_sources_unavailable: int = 0


def decide_envelope_status(tool: str, outcome: Outcome) -> tuple[Status, list[ErrorItem]]:
    if outcome.gate_blocked is not None:
        return "blocked", [outcome.gate_blocked]
    if outcome.need_ambiguous:
        return "needs_human", [
            ErrorItem(
                code=ErrorCode.AMBIGUOUS_ITEM,
                message="The discovery scope needs clarification.",
                retryable=False,
            )
        ]
    if outcome.blocking_open_items:
        return "needs_human", []
    if outcome.offline_missing == "no_snapshot":
        return "abstained", [
            ErrorItem(
                code=ErrorCode.OFFLINE_NO_SNAPSHOT,
                message="No offline snapshot is available.",
                retryable=False,
            )
        ]
    finding_count = (
        outcome.eligible_count
        if tool == "vendor_discovery.find_vendors"
        else outcome.resolved_count
    )
    if outcome.offline_missing == "lacks_scope" or not finding_count:
        return "abstained", [
            ErrorItem(
                code=ErrorCode.INSUFFICIENT_EVIDENCE,
                message="The available sources did not support a result.",
                retryable=False,
            )
        ]
    errors: list[ErrorItem] = []
    if outcome.budget_exhausted:
        errors.append(
            ErrorItem(
                code=ErrorCode.BUDGET_EXHAUSTED,
                message="The discovery budget was exhausted.",
                retryable=False,
            )
        )
    if outcome.channels_unavailable or outcome.check_sources_unavailable:
        errors.append(
            ErrorItem(
                code=ErrorCode.SOURCE_UNAVAILABLE,
                message="A discovery source was unavailable.",
                retryable=True,
            )
        )
    return ("partial", errors) if errors else ("complete", [])
