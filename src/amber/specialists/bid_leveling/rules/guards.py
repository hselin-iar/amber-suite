"""DOC3 guard rules BL-22..BL-25 (price-free handoffs, price_view, isolation, n<3)."""

from __future__ import annotations

from collections.abc import Sequence

from amber.specialists.bid_leveling.domain.money import money_in_text
from amber.specialists.bid_leveling.ids import BL_22, BL_23, BL_24, BL_25
from amber.specialists.bid_leveling.models import RuleCheck, RuleEffect
from amber.specialists.bid_leveling.open_items import make_open_item

__all__ = ["check_bl22", "check_bl23", "check_bl24", "check_bl25"]


def check_bl22(
    quote_text: str, *, has_price_evidence: bool, bidder_id: str | None = None
) -> RuleEffect:
    """BL-22: withhold handoffs referencing price evidence or money in clause text."""
    if has_price_evidence or money_in_text(quote_text):
        return RuleEffect(
            rule_id=BL_22,
            checks=(
                RuleCheck(BL_22, "fail", bidder_id, "BL-22 price evidence blocked from handoff"),
            ),
            open_items=(
                make_open_item(
                    reason_code="HUMAN_LOOKUP_REQUIRED",
                    blocking=False,
                    owner_role="procurement_coordinator",
                    bidder_id=bidder_id,
                    question=(
                        "Supply a price-free document copy or redacted clause excerpt "
                        "for upstream handoff."
                    ),
                ),
            ),
            metadata={"send_handoff": False},
        )
    return RuleEffect(
        rule_id=BL_22,
        checks=(RuleCheck(BL_22, "pass", bidder_id, "BL-22 price-free verified"),),
        metadata={"send_handoff": True},
    )


def check_bl23(finding_type: str, *, price_view: bool) -> RuleEffect:
    """BL-23: record PRICE_VIEW_REQUIRED skipped check when viewer lacks `access.price_view`."""
    if price_view:
        return RuleEffect(
            rule_id=BL_23,
            checks=(RuleCheck(BL_23, "pass", finding_type, "BL-23 price_view granted"),),
        )
    return RuleEffect(
        rule_id="PRICE_VIEW_REQUIRED",
        checks=(
            RuleCheck(
                "PRICE_VIEW_REQUIRED",
                "skipped",
                finding_type,
                f"Price fields redacted on {finding_type} without access.price_view",
            ),
        ),
    )


def check_bl24(
    expected_scope_id: str, bidder_id: str, scopes_read: Sequence[str], *, step_id: str = "unit"
) -> RuleEffect:
    """BL-24 / DE-4: read outside bidder+package scope -> violation=True, SCOPE_VIOLATION."""
    unique_scopes = sorted(set(scopes_read))
    violation = any(s != expected_scope_id for s in unique_scopes)
    payload = {
        "step_id": step_id,
        "bidder_id": bidder_id,
        "scope_ids_read": unique_scopes,
        "violation": violation,
    }
    if not violation:
        return RuleEffect(
            rule_id=BL_24,
            checks=(RuleCheck(BL_24, "pass", bidder_id, "BL-24 bidder isolation maintained"),),
            findings=(("isolation_check", payload),),
        )
    return RuleEffect(
        rule_id=BL_24,
        checks=(RuleCheck(BL_24, "fail", bidder_id, "BL-24 cross-bidder scope violation"),),
        findings=(("isolation_check", payload),),
        status_floor="blocked",
        metadata={"error_code": "SCOPE_VIOLATION"},
    )


def check_bl25(peer_count: int, *, min_n: int = 3) -> RuleEffect:
    """BL-25: peer statistics with n < min_n are suppressed (`n/a`), never computed."""
    if peer_count < min_n:
        return RuleEffect(
            rule_id=BL_25,
            checks=(RuleCheck(BL_25, "skipped", None, f"n/a: peer sample {peer_count} < {min_n}"),),
        )
    return RuleEffect(
        rule_id=BL_25,
        checks=(RuleCheck(BL_25, "pass", None, f"Peer sample size {peer_count} >= {min_n}"),),
    )
