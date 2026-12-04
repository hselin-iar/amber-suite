"""Deterministic item evaluation: need-by, P10/P50/P80, slack, and what-if finish shift."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Literal

from amber.core.contract import MilestoneEvent
from amber.core.contract.tasks.schedule_risk import ChainStage, ForecastBasis
from amber.specialists.schedule_risk.domain.anchors import event_date, scenario_anchor
from amber.specialists.schedule_risk.domain.calendars import add_workdays, workdays_between
from amber.specialists.schedule_risk.domain.chain import normalise_to_pair
from amber.specialists.schedule_risk.domain.cpm import run_cpm
from amber.specialists.schedule_risk.domain.lognormal import derive_p10
from amber.specialists.schedule_risk.domain.rr import build_rr_assumption
from amber.specialists.schedule_risk.domain.whatif import delay_override, finish_effect
from amber.specialists.schedule_risk.ids import computation_id
from amber.specialists.schedule_risk.models import (
    CpmResult,
    ItemEvaluation,
    ItemFacts,
    ScheduleModel,
    WorkCalendar,
)

__all__ = ["evaluate_item"]


def _stage_ref(facts: ItemFacts, stage: ChainStage) -> str | None:
    return next(
        (row.activity_ref for row in facts.chain.stages if row.stage == stage and row.activity_ref),
        None,
    )


def _act_cal(model: ScheduleModel, activity_ref: str | None) -> WorkCalendar:
    if activity_ref and activity_ref in model.activities:
        cid = model.activities[activity_ref].calendar_id
        if cid and cid in model.calendars:
            return model.calendars[cid]
    return model.calendars[model.default_calendar_id]


def _add_lead_duration(
    anchor_date: date,
    days: int,
    calendar_kind: str,
    deliver_cal: WorkCalendar,
) -> date:
    if calendar_kind == "CALENDAR_DAYS":
        return anchor_date + timedelta(days=days)
    return add_workdays(deliver_cal, anchor_date, days)


def evaluate_item(
    model: ScheduleModel,
    facts: ItemFacts,
    base: CpmResult,
    cfg: Mapping[str, Any],
    *,
    clock_start_override: MilestoneEvent | None = None,
) -> ItemEvaluation:
    """Compute DOC2 §S.4 steps 1-4 for one (item, scenario) pair without assigning risk class."""
    proj_cal = model.calendars[model.default_calendar_id]
    set_ref = _stage_ref(facts, ChainStage.SET)
    del_ref = _stage_ref(facts, ChainStage.DELIVER)
    deliver_cal = _act_cal(model, del_ref)

    controlling_ref: str | None = None
    computed_need_by: date | None = None
    if set_ref and set_ref in base.ls:
        controlling_ref = set_ref
        computed_need_by = base.ls[set_ref]
    elif del_ref and del_ref in base.lf:
        controlling_ref = del_ref
        computed_need_by = base.lf[del_ref]

    need_by = facts.need_by_override if facts.need_by_override is not None else computed_need_by
    total_float_wd = base.total_float_wd.get(del_ref) if del_ref else None

    rr = build_rr_assumption(model, facts.chain, facts.compliance, cfg)
    comp_ids: list[str] = [base.computation_id]
    avail_p10: date | None = None
    avail_p50: date | None = None
    avail_p80: date | None = None
    anchor_p50_date: date | None = None
    avail_p50_days: int | None = None
    avail_cal_kind: Literal["CALENDAR_DAYS", "WORKING_DAYS"] = "CALENDAR_DAYS"
    deterministic = False
    basis: ForecastBasis = "schedule_only"

    if facts.claim is not None:
        basis = "bid_claim"
        claim = facts.claim
        if claim.delivery_date is not None:
            avail_p50 = claim.delivery_date
            avail_p80 = claim.delivery_date
            anchor_p50_date = claim.delivery_date
            avail_p50_days = 0
            avail_cal_kind = "CALENDAR_DAYS"
            deterministic = True
        else:
            low_w = (
                claim.delivery_weeks_low
                if claim.delivery_weeks_low is not None
                else claim.delivery_weeks_high
            )
            high_w = (
                claim.delivery_weeks_high
                if claim.delivery_weeks_high is not None
                else claim.delivery_weeks_low
            )
            if low_w is not None and high_w is not None:
                deterministic = low_w == high_w
                anc_p50 = scenario_anchor(
                    model,
                    facts.chain,
                    base,
                    claim,
                    facts.actuals,
                    clock_start_override=clock_start_override,
                    rr_extra_wd=(rr.extra_cycle_working_days or Decimal("0"))
                    if "p50" in rr.applied_at
                    else Decimal("0"),
                    rr_extra_cd=(rr.extra_cycle_calendar_days or 0)
                    if "p50" in rr.applied_at
                    else 0,
                )
                anc_p80 = scenario_anchor(
                    model,
                    facts.chain,
                    base,
                    claim,
                    facts.actuals,
                    clock_start_override=clock_start_override,
                    rr_extra_wd=(rr.extra_cycle_working_days or Decimal("0"))
                    if "p80" in rr.applied_at
                    else Decimal("0"),
                    rr_extra_cd=(rr.extra_cycle_calendar_days or 0)
                    if "p80" in rr.applied_at
                    else 0,
                )
                if anc_p50 is not None:
                    days_low = round(float(low_w) * 7)
                    anchor_p50_date = anc_p50.date
                    avail_p50_days = days_low
                    avail_cal_kind = "CALENDAR_DAYS"
                    avail_p50 = anc_p50.date + timedelta(days=days_low)
                if anc_p80 is not None:
                    avail_p80 = anc_p80.date + timedelta(days=round(float(high_w) * 7))

    elif facts.lead_time is not None:
        basis = "lead_time"
        lt = facts.lead_time
        deterministic = (not lt.spread_present) or (lt.p80_days <= lt.p50_days)
        pair_plan = normalise_to_pair(lt, facts.chain, facts.actuals)
        if pair_plan.ok:
            cal_kind = lt.milestone_pair.calendar
            anc_p50 = event_date(
                model,
                facts.chain,
                base,
                lt.milestone_pair.start_event,
                facts.actuals,
                rr_extra_wd=(rr.extra_cycle_working_days or Decimal("0"))
                if "p50" in rr.applied_at
                else Decimal("0"),
                rr_extra_cd=(rr.extra_cycle_calendar_days or 0) if "p50" in rr.applied_at else 0,
            )
            anc_p80 = event_date(
                model,
                facts.chain,
                base,
                lt.milestone_pair.start_event,
                facts.actuals,
                rr_extra_wd=(rr.extra_cycle_working_days or Decimal("0"))
                if "p80" in rr.applied_at
                else Decimal("0"),
                rr_extra_cd=(rr.extra_cycle_calendar_days or 0) if "p80" in rr.applied_at else 0,
            )
            if anc_p50 is not None:
                anchor_p50_date = anc_p50.date
                avail_p50_days = lt.p50_days
                avail_cal_kind = cal_kind
                avail_p50 = _add_lead_duration(anc_p50.date, lt.p50_days, cal_kind, deliver_cal)
                p10_days = (
                    lt.p10_days
                    if lt.p10_days is not None
                    else (
                        round(derive_p10(float(lt.p50_days), float(lt.p80_days)))
                        if not deterministic
                        else None
                    )
                )
                if p10_days is not None:
                    avail_p10 = _add_lead_duration(anc_p50.date, p10_days, cal_kind, deliver_cal)
            if anc_p80 is not None:
                avail_p80 = _add_lead_duration(anc_p80.date, lt.p80_days, cal_kind, deliver_cal)

    else:
        deterministic = True

    slack_p50_wd = (
        workdays_between(deliver_cal, avail_p50, need_by)
        if avail_p50 is not None and need_by is not None
        else None
    )
    slack_p80_wd = (
        workdays_between(deliver_cal, avail_p80, need_by)
        if avail_p80 is not None and need_by is not None
        else None
    )

    delay_p50_wd: int | None = None
    delay_p80_wd: int | None = None
    shift_p50_wd: int | None = None
    shift_p80_wd: int | None = None
    whatif_p50_finish: date | None = None
    whatif_p80_finish: date | None = None

    if del_ref and del_ref in base.ef:
        del_ef = base.ef[del_ref]
        if avail_p50 is not None:
            delay_p50_wd = max(0, workdays_between(deliver_cal, del_ef, avail_p50))
            res_p50 = run_cpm(model, overrides=[delay_override(del_ref, avail_p50, "what_if:p50")])
            comp_ids.append(res_p50.computation_id)
            shift_p50_wd = finish_effect(proj_cal, base, res_p50)
            whatif_p50_finish = res_p50.finish_date
        if avail_p80 is not None:
            delay_p80_wd = max(0, workdays_between(deliver_cal, del_ef, avail_p80))
            res_p80 = run_cpm(model, overrides=[delay_override(del_ref, avail_p80, "what_if:p80")])
            comp_ids.append(res_p80.computation_id)
            shift_p80_wd = finish_effect(proj_cal, base, res_p80)
            whatif_p80_finish = res_p80.finish_date

    out_hash = computation_id(
        "EVAL",
        facts.item_id,
        facts.scenario_label,
        need_by,
        avail_p10,
        avail_p50,
        avail_p80,
        slack_p50_wd,
        slack_p80_wd,
        delay_p50_wd,
        delay_p80_wd,
        shift_p50_wd,
        shift_p80_wd,
        deterministic,
        basis,
    )
    return ItemEvaluation(
        need_by=need_by,
        controlling_activity_ref=controlling_ref,
        total_float_wd=total_float_wd,
        avail_p10=avail_p10,
        avail_p50=avail_p50,
        avail_p80=avail_p80,
        slack_p50_wd=slack_p50_wd,
        slack_p80_wd=slack_p80_wd,
        delay_p50_wd=delay_p50_wd,
        delay_p80_wd=delay_p80_wd,
        shift_p50_wd=shift_p50_wd,
        shift_p80_wd=shift_p80_wd,
        rr=rr,
        deterministic=deterministic,
        basis=basis,
        computation_ids=tuple(dict.fromkeys(comp_ids)),
        output_hash=out_hash,
        anchor_p50_date=anchor_p50_date,
        avail_p50_days=avail_p50_days,
        avail_calendar=avail_cal_kind,
        whatif_p50_finish=whatif_p50_finish,
        whatif_p80_finish=whatif_p80_finish,
        clock_start_used=(
            str(clock_start_override)
            if clock_start_override is not None
            else (facts.claim.delivery_clock_start if facts.claim is not None else None)
        ),
    )
