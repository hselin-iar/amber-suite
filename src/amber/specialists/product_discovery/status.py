"""Decide the envelope and review status from observed run facts."""

from collections.abc import Sequence

from amber.core.contract import ErrorItem, Finding, OpenItem, Review
from amber.core.contract.base import Status
from amber.core.contract.registries import ErrorCode


def decide_status(
    blocked: ErrorItem | None,
    open_items: Sequence[OpenItem],
    n_released: int,
    a1_h9: bool,
    budget_exhausted: bool,
    h2_pending: bool,
) -> tuple[Status, list[ErrorItem]]:
    if blocked is not None:
        return "blocked", [blocked]
    if any(item.blocking for item in open_items):
        return "needs_human", []
    if n_released and budget_exhausted:
        return "partial", [
            ErrorItem(
                code=ErrorCode.BUDGET_EXHAUSTED,
                message="Product discovery budget exhausted.",
                retryable=False,
            ),
        ]
    if n_released and h2_pending:
        return "partial", []
    if a1_h9:
        return "abstained", [
            ErrorItem(
                code=ErrorCode.OFFLINE_NO_SNAPSHOT,
                message="No matching offline snapshot is available.",
                retryable=False,
            ),
        ]
    if not n_released:
        return "abstained", [
            ErrorItem(
                code=ErrorCode.INSUFFICIENT_EVIDENCE,
                message="No candidate passed verification.",
                retryable=False,
            ),
        ]
    return "complete", []


def decide_review(findings: Sequence[Finding], open_items: Sequence[OpenItem]) -> Review:
    required = any(item.blocking for item in open_items) or any(
        finding.type == "product_discovery.candidate_product" for finding in findings
    )
    return Review(
        status="REQUIRED" if required else "NOT_REQUIRED",
        reviewer_role="engineer_of_record" if required else None,
    )
