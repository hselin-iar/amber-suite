"""Procurement-item rules SR-5, SR-6, SR-10, SR-13, SR-17 and PC check re-exports."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, cast

from amber.core.contract.tasks.schedule_risk import (
    COMPLIANCE_TOUCHING,
    WEAK_LINK_BASES,
    LinkStatus,
    MitigationCode,
)
from amber.specialists.schedule_risk.config import rulepack_value
from amber.specialists.schedule_risk.ids import SR_5, SR_6, SR_10, SR_13, SR_17
from amber.specialists.schedule_risk.models import (
    CheckRecord,
    ItemEvaluation,
    LeadTimeView,
    LinkRecordSet,
    PairPlan,
    RuleOutcome,
    ScenarioClaim,
)
from amber.specialists.schedule_risk.rules.dcma import evaluate_all_pc, evaluate_check

__all__ = [
    "check_sr_5",
    "check_sr_6",
    "check_sr_10",
    "check_sr_13",
    "check_sr_17",
    "evaluate_all_pc",
    "evaluate_check",
]


def _near_critical_wd(cfg: Mapping[str, Any]) -> int:
    return int(rulepack_value(cfg, "near_critical_wd", default=10))


def _alt_clock_starts(cfg: Mapping[str, Any]) -> list[str]:
    val = rulepack_value(cfg, "sr17_alternate_clock_starts")
    if isinstance(val, Sequence) and not isinstance(val, str):
        return [str(v) for v in cast(Sequence[Any], val)]
    return ["PO_PLACED", "SUBMITTAL_APPROVED"]


def check_sr_5(item_id: str, link: LinkRecordSet) -> RuleOutcome:
    """SR-5: unlinked item or constraint-only/LOE-only link -> item_unlinked + LINK_UNCONFIRMED."""
    has_deliver = any(st.value == "DELIVER" for st in link.links_by_stage)
    if link.links_by_stage and has_deliver and link.unlinked_reason is None:
        return RuleOutcome(
            rule_id=SR_5,
            checks=(CheckRecord(SR_5, "pass", item_id, "SR-5 item linked"),),
        )
    candidates = [
        {"activity_ref": c.activity_ref, "score": str(c.score), "basis": c.basis.value}
        for c in link.candidates[:5]
    ]
    return RuleOutcome(
        rule_id=SR_5,
        checks=(
            CheckRecord(
                SR_5, "fail", item_id, f"SR-5 unlinked: {link.unlinked_reason or 'missing_deliver'}"
            ),
        ),
        findings=(
            (
                "item_unlinked",
                {
                    "item_id": item_id,
                    "reason": link.unlinked_reason or "no_deliver_link",
                    "candidates": candidates,
                },
            ),
        ),
        open_items=(
            {
                "reason_code": "LINK_UNCONFIRMED",
                "blocking": True,
                "owner_role": "scheduler",
                "item_id": item_id,
                "question": f"Confirm schedule activity link for {item_id}.",
            },
        ),
    )


def check_sr_6(
    item_id: str,
    lead_time: LeadTimeView | None,
    claim: ScenarioClaim | None,
) -> RuleOutcome:
    """SR-6: missing basis -> EXPERT_ESTIMATE_NEEDED; zero spread -> deterministic=True."""
    if lead_time is None and claim is None:
        return RuleOutcome(
            rule_id=SR_6,
            checks=(CheckRecord(SR_6, "fail", item_id, "SR-6 no lead time basis"),),
            open_items=(
                {
                    "reason_code": "EXPERT_ESTIMATE_NEEDED",
                    "blocking": True,
                    "owner_role": "procurement_manager",
                    "item_id": item_id,
                    "question": f"Supply lead-time estimate with basis for {item_id}.",
                },
            ),
            metadata={"has_basis": False, "deterministic": True},
        )

    deterministic = False
    if claim is not None:
        if claim.delivery_date is not None:
            deterministic = True
        elif claim.delivery_weeks_low is not None and claim.delivery_weeks_high is not None:
            deterministic = claim.delivery_weeks_low == claim.delivery_weeks_high
    elif lead_time is not None:
        deterministic = (not lead_time.spread_present) or (lead_time.p80_days <= lead_time.p50_days)

    assumptions: tuple[dict[str, Any], ...] = ()
    if deterministic:
        assumptions = (
            {
                "item_id": item_id,
                "rule_id": SR_6,
                "kind": "deterministic_single_value",
                "message": (
                    "Single-point duration has no P50/P80 spread and cannot yield "
                    "no_impact_current_logic."
                ),
            },
        )

    return RuleOutcome(
        rule_id=SR_6,
        checks=(CheckRecord(SR_6, "pass", item_id, "SR-6 lead-time basis verified"),),
        assumptions=assumptions,
        metadata={"has_basis": True, "deterministic": deterministic},
    )


def check_sr_10(
    item_id: str,
    option_code: MitigationCode,
    *,
    candidate_document_ids: Sequence[str] = (),
    requirement_set_id: str | None = None,
) -> RuleOutcome:
    """SR-10: compliance-touching option requires compliance check; never shortcuts review."""
    if option_code not in COMPLIANCE_TOUCHING:
        return RuleOutcome(
            rule_id=SR_10,
            checks=(CheckRecord(SR_10, "pass", item_id, "SR-10 option does not touch compliance"),),
            metadata={"requires_compliance_check": False},
        )

    return RuleOutcome(
        rule_id=SR_10,
        checks=(
            CheckRecord(
                SR_10, "pass", item_id, f"SR-10 compliance review required for {option_code.value}"
            ),
        ),
        open_items=(
            {
                "reason_code": "COMPLIANCE_PENDING",
                "blocking": False,
                "owner_role": "design_reviewer",
                "item_id": item_id,
                "question": f"Verify compliance before adopting {option_code.value} for {item_id}.",
            },
        ),
        metadata={
            "requires_compliance_check": True,
            "emit_sr_ho_4": option_code == MitigationCode.ALTERNATE_PRODUCT,
            "emit_sr_ho_5": option_code == MitigationCode.ALTERNATE_SOURCE,
            "emit_sr_ho_6": bool(candidate_document_ids) and requirement_set_id is not None,
        },
    )


def check_sr_13(
    item_id: str,
    link: LinkRecordSet,
    ev: ItemEvaluation,
    cfg: Mapping[str, Any],
) -> RuleOutcome:
    """SR-13: weak or tied link with impact/near-critical slack requires human link confirmation."""
    near_crit = _near_critical_wd(cfg)
    has_weak = any(
        lnk.link_basis in WEAK_LINK_BASES
        or (lnk.link_status == LinkStatus.proposed and len(lnk.alternate_activity_refs) > 0)
        for lnk in link.links_by_stage.values()
    )
    material = (
        (ev.shift_p50_wd or 0) > 0
        or (ev.shift_p80_wd or 0) > 0
        or (ev.slack_p80_wd is not None and ev.slack_p80_wd < near_crit)
    )
    if not (has_weak and material):
        return RuleOutcome(
            rule_id=SR_13,
            checks=(CheckRecord(SR_13, "pass", item_id, "SR-13 link strength sufficient"),),
        )

    return RuleOutcome(
        rule_id=SR_13,
        checks=(CheckRecord(SR_13, "pass", item_id, "SR-13 weak link requires confirmation"),),
        open_items=(
            {
                "reason_code": "LINK_UNCONFIRMED",
                "blocking": True,
                "owner_role": "scheduler",
                "item_id": item_id,
                "decision_kind": "link_confirmation",
                "question": f"Confirm weak link for material-risk item {item_id}.",
            },
        ),
        status_floor="needs_human",
    )


def check_sr_17(
    claim: ScenarioClaim | None,
    pair_plan: PairPlan | None,
    cfg: Mapping[str, Any],
) -> RuleOutcome:
    """SR-17: UNKNOWN clock or unanchored pair triggers MILESTONE_PAIR_NEEDED."""
    if claim is None:
        return RuleOutcome(
            rule_id=SR_17,
            checks=(CheckRecord(SR_17, "pass", None, "SR-17 no scenario claim"),),
        )
    unk = claim.delivery_clock_start == "UNKNOWN"
    bad_pair = pair_plan is not None and not pair_plan.ok
    if not (unk or bad_pair):
        return RuleOutcome(
            rule_id=SR_17,
            checks=(CheckRecord(SR_17, "pass", claim.item_id, "SR-17 milestone pair anchored"),),
        )

    alternates = _alt_clock_starts(cfg) if unk else []
    return RuleOutcome(
        rule_id=SR_17,
        checks=(
            CheckRecord(
                SR_17, "fail", claim.item_id, "SR-17 clock start or milestone pair unresolved"
            ),
        ),
        open_items=(
            {
                "reason_code": "MILESTONE_PAIR_NEEDED",
                "blocking": True,
                "owner_role": "procurement_manager",
                "item_id": claim.item_id,
                "scenario_label": claim.scenario_label,
                "question": (
                    f"Clarify delivery clock start for {claim.item_id} ({claim.scenario_label})."
                ),
            },
        ),
        metadata={"alternate_clock_starts": alternates},
    )
