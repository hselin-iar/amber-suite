"""SR-14 revise-and-resubmit assumption rule outcome."""

from __future__ import annotations

from amber.specialists.schedule_risk.ids import SR_14
from amber.specialists.schedule_risk.models import CheckRecord, RrAssumption, RuleOutcome

__all__ = ["check_sr_14"]


def check_sr_14(
    item_id: str,
    rr: RrAssumption,
    *,
    has_compliance: bool,
    long_lead: bool,
) -> RuleOutcome:
    """Emit SR-14 editable R&R assumption and flag whether SR-HO-3 compliance handoff applies."""
    assumption = {
        "item_id": item_id,
        "rule_id": SR_14,
        "probability": str(rr.probability),
        "basis": rr.basis,
        "extra_cycle_calendar_days": rr.extra_cycle_calendar_days,
        "extra_cycle_working_days": (
            str(rr.extra_cycle_working_days) if rr.extra_cycle_working_days is not None else None
        ),
        "applied_at": sorted(rr.applied_at),
        "config_keys": list(rr.config_keys),
        "editable_by_human": True,
    }
    return RuleOutcome(
        rule_id=SR_14,
        checks=(
            CheckRecord(
                SR_14, "pass", item_id, f"SR-14 R&R probability {rr.probability} ({rr.basis})"
            ),
        ),
        assumptions=(assumption,),
        metadata={"emit_sr_ho_3": (not has_compliance) and long_lead},
    )
