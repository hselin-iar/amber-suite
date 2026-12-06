"""Milestone event anchoring and scenario clock handling (DOC3 §P.3.2)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import timedelta
from decimal import Decimal

from amber.core.contract import MilestoneEvent
from amber.core.contract.tasks.schedule_risk import ChainStage
from amber.specialists.schedule_risk.domain.cpm import run_cpm
from amber.specialists.schedule_risk.domain.events import CLOCK_ANCHOR_STAGE
from amber.specialists.schedule_risk.models import (
    ActualInput,
    AnchorDate,
    CpmResult,
    Override,
    ProcurementChain,
    ScenarioClaim,
    ScheduleModel,
)

__all__ = ["event_date", "scenario_anchor"]


def _stage_ref(chain: ProcurementChain, stage: ChainStage) -> str | None:
    return next(
        (row.activity_ref for row in chain.stages if row.stage == stage and row.activity_ref),
        None,
    )


def event_date(
    model: ScheduleModel,
    chain: ProcurementChain,
    cpm: CpmResult,
    event: MilestoneEvent,
    actuals: Mapping[MilestoneEvent, ActualInput],
    *,
    rr_extra_wd: Decimal = Decimal("0"),
    rr_extra_cd: int = 0,
) -> AnchorDate | None:
    """Resolve a milestone event date from evidenced actuals or CPM anchor-stage EF."""
    if event in actuals:
        act_in = actuals[event]
        return AnchorDate(
            date=act_in.date,
            source=f"actual:{act_in.evidence_id}",
            actual=True,
        )

    stage = CLOCK_ANCHOR_STAGE.get(event)
    if stage is None:
        return None
    ref = _stage_ref(chain, stage)
    if ref is None or ref not in cpm.ef:
        return None

    rev_ref = _stage_ref(chain, ChainStage.SUBMITTAL_REVIEW)
    if rr_extra_wd > 0 and rev_ref is not None and rev_ref in model.activities:
        rev_act = model.activities[rev_ref]
        override = Override(
            kind="duration_wd",
            activity_ref=rev_ref,
            pred_ref=None,
            succ_ref=None,
            value=rev_act.original_duration_wd + rr_extra_wd,
            reason="SR-14",
        )
        rr_cpm = run_cpm(model, overrides=[override])
        return AnchorDate(
            date=rr_cpm.ef[ref],
            source=f"cpm_rr:{rr_cpm.computation_id}:{ref}",
            actual=False,
        )

    anchor_dt = cpm.ef[ref]
    if rr_extra_cd > 0:
        anchor_dt = anchor_dt + timedelta(days=rr_extra_cd)
    return AnchorDate(
        date=anchor_dt,
        source=f"cpm:{cpm.computation_id}:{ref}",
        actual=False,
    )


def scenario_anchor(
    model: ScheduleModel,
    chain: ProcurementChain,
    cpm: CpmResult,
    claim: ScenarioClaim,
    actuals: Mapping[MilestoneEvent, ActualInput],
    *,
    clock_start_override: MilestoneEvent | None = None,
    rr_extra_wd: Decimal = Decimal("0"),
    rr_extra_cd: int = 0,
) -> AnchorDate | None:
    """Resolve scenario clock-start anchor date, honouring award_by_date for PO_PLACED."""
    clock = clock_start_override or claim.delivery_clock_start
    if clock == "UNKNOWN":
        return None

    # mypy/pyright know all valid MilestoneEvent names
    ms_event: MilestoneEvent = clock  # type: ignore[assignment]
    base_anchor = event_date(
        model,
        chain,
        cpm,
        ms_event,
        actuals,
        rr_extra_wd=rr_extra_wd,
        rr_extra_cd=rr_extra_cd,
    )
    if (
        ms_event == "PO_PLACED"
        and claim.award_by_date is not None
        and (base_anchor is None or claim.award_by_date > base_anchor.date)
    ):
        return AnchorDate(
            date=claim.award_by_date,
            source=f"award_by_date:{claim.delivery_evidence_id}",
            actual=False,
        )
    return base_anchor
