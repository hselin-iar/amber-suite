"""Clarification lint rule BL-17 (CG-2 rewrite/drop, CG-3 review flag)."""

from __future__ import annotations

from collections.abc import Sequence

from amber.specialists.bid_leveling.clarify.lint import check_cg2, check_cg3
from amber.specialists.bid_leveling.config import BlConfig
from amber.specialists.bid_leveling.ids import BL_17
from amber.specialists.bid_leveling.models import RuleCheck, RuleEffect

__all__ = ["check_bl17"]


def check_bl17(
    question_text: str,
    *,
    bidder_id: str,
    other_bidder_names: Sequence[str],
    other_bidder_identifiers: Sequence[str],
    other_bidder_amounts: Sequence[str],
    rewrites_used: int,
    cfg: BlConfig,
) -> RuleEffect:
    """BL-17: CG-2 failure blocks after 1 rewrite (`POLICY_BLOCKED`); CG-3 flags for review."""
    cg2 = check_cg2(
        question_text,
        bidder_id=bidder_id,
        other_bidder_names=other_bidder_names,
        other_bidder_identifiers=other_bidder_identifiers,
        other_bidder_amounts=other_bidder_amounts,
        cfg=cfg,
    )
    cg3 = check_cg3(question_text)
    if not cg2.passed:
        drop = rewrites_used >= 1
        return RuleEffect(
            rule_id=BL_17,
            checks=(RuleCheck(BL_17, "fail", bidder_id, f"BL-17 CG-2 failed: {cg2.reasons}"),),
            status_floor="blocked" if drop else None,
            metadata={
                "cg2_pass": False,
                "cg3_flag": cg3,
                "drop": drop,
                "error_code": "POLICY_BLOCKED" if drop else None,
            },
        )
    return RuleEffect(
        rule_id=BL_17,
        checks=(RuleCheck(BL_17, "pass", bidder_id, "BL-17 CG-2 passed"),),
        metadata={"cg2_pass": True, "cg3_flag": cg3, "drop": False},
    )
