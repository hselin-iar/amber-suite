"""10-branch risk classification (first match wins) and SR-7 watch rule (DOC3 §P.3.6)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Any

from amber.core.contract.tasks.schedule_risk import (
    WEAK_LINK_BASES,
    HealthStatus,
    LinkStatus,
    RiskClass,
)
from amber.specialists.schedule_risk.config import rulepack_value
from amber.specialists.schedule_risk.ids import SR_3, SR_4, SR_5, SR_6, SR_7, SR_12, SR_13
from amber.specialists.schedule_risk.models import (
    CheckRecord,
    ClassDecision,
    ClassFacts,
    ItemEvaluation,
    RuleOutcome,
)

__all__ = ["check_sr_7", "classify"]


def _near_critical_wd(cfg: Mapping[str, Any]) -> int:
    return int(rulepack_value(cfg, "near_critical_wd", default=10))


def _classify_post_link(facts: ClassFacts) -> tuple[RiskClass, tuple[str, ...]]:
    if not facts.has_lead_time_basis:
        return RiskClass.cannot_determine, (SR_6,)
    if facts.date_conflict:
        return RiskClass.cannot_determine, (SR_3,)
    if facts.ev.avail_p50 is None and facts.ev.avail_p80 is None:
        return RiskClass.cannot_determine, (SR_6,)
    shift_p50 = facts.ev.shift_p50_wd or 0
    shift_p80 = facts.ev.shift_p80_wd or 0
    slack_p80 = facts.ev.slack_p80_wd
    if shift_p50 > 0:
        return RiskClass.can_delay_finish, ()
    if shift_p50 == 0 and shift_p80 > 0:
        return RiskClass.watch, (SR_7,)
    if (
        shift_p50 == 0
        and shift_p80 == 0
        and slack_p80 is not None
        and slack_p80 < facts.near_critical_wd
    ):
        return RiskClass.watch, (SR_7,)
    if facts.deterministic:
        return RiskClass.watch, (SR_6,)
    return RiskClass.no_impact_current_logic, ()


def classify(facts: ClassFacts) -> ClassDecision:
    """Apply the DOC3 §P.3.6 10-branch first-match-wins classification table."""
    if facts.health == HealthStatus.unusable:
        return ClassDecision(RiskClass.cannot_determine, (SR_12, SR_4))
    if facts.health == HealthStatus.restricted:
        return ClassDecision(RiskClass.cannot_determine, (SR_4,))
    if facts.link_status is None or facts.link_basis is None:
        return ClassDecision(RiskClass.cannot_determine, (SR_5,))

    raw_class, raw_rules = _classify_post_link(facts)

    shift_p50 = facts.ev.shift_p50_wd or 0
    shift_p80 = facts.ev.shift_p80_wd or 0
    slack_p80 = facts.ev.slack_p80_wd
    weak_link = (facts.link_basis in WEAK_LINK_BASES) or (facts.link_status == LinkStatus.proposed)
    if weak_link and (
        shift_p50 > 0
        or shift_p80 > 0
        or (slack_p80 is not None and slack_p80 < facts.near_critical_wd)
    ):
        return ClassDecision(
            risk_class=RiskClass.cannot_determine,
            rule_ids=(SR_13,),
            held_class=raw_class,
            withheld_by=SR_13,
        )

    return ClassDecision(risk_class=raw_class, rule_ids=raw_rules)


def check_sr_7(
    item_id: str,
    ev: ItemEvaluation,
    decision_date: date | None,
    cfg: Mapping[str, Any],
    *,
    methods_disagree: bool = False,
) -> RuleOutcome:
    """Evaluate SR-7 watch trigger and MITIGATION_DECISION_NEEDED non-blocking open item."""
    near_crit = _near_critical_wd(cfg)
    shift_p50 = ev.shift_p50_wd or 0
    shift_p80 = ev.shift_p80_wd or 0
    near_slack = ev.slack_p80_wd is not None and ev.slack_p80_wd < near_crit
    triggered = (shift_p50 == 0 and (shift_p80 > 0 or near_slack)) or methods_disagree
    if not triggered:
        return RuleOutcome(
            rule_id=SR_7,
            checks=(CheckRecord(SR_7, "pass", item_id, "SR-7 not triggered"),),
        )

    open_item = {
        "reason_code": "MITIGATION_DECISION_NEEDED",
        "blocking": False,
        "owner_role": "project_manager",
        "item_id": item_id,
        "deadline": decision_date.isoformat() if decision_date is not None else None,
        "question": (
            f"Accept watch status or choose mitigation for {item_id}"
            + (
                f" by {decision_date.isoformat()}?"
                if decision_date is not None
                else " (decision window already passed)?"
            )
        ),
    }
    return RuleOutcome(
        rule_id=SR_7,
        checks=(CheckRecord(SR_7, "pass", item_id, "SR-7 watch triggered"),),
        open_items=(open_item,),
    )
