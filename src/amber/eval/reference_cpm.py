"""Independent pure-Python reference CPM solver (DOC3-schedule_risk §P.10).

Shares zero code with ``amber.specialists.schedule_risk.domain``.
"""

from __future__ import annotations

import hashlib
import heapq
import json
from collections.abc import Sequence
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

from amber.core.contract.tasks.schedule_risk import (
    ConstraintType,
    LagCalendar,
    ProgressedMode,
    TotalFloatMode,
)
from amber.specialists.schedule_risk.models import (
    Activity,
    CpmResult,
    Override,
    Relationship,
    ScheduleModel,
    WorkCalendar,
)

__all__ = ["solve_reference_cpm"]

_TWENTY_FOUR_HOUR_CAL = WorkCalendar(
    calendar_id="__reference_24h__",
    name="Reference 24-hour",
    work_weekdays=frozenset({0, 1, 2, 3, 4, 5, 6}),
    hours_per_day=Decimal("24"),
    exceptions={},
    is_default=False,
)

_FALLBACK_5DAY_CAL = WorkCalendar(
    calendar_id="__reference_5day__",
    name="Reference 5-day",
    work_weekdays=frozenset({0, 1, 2, 3, 4}),
    hours_per_day=Decimal("8"),
    exceptions={},
    is_default=True,
)

_EARLY_START_CONSTRAINTS = frozenset(
    {
        ConstraintType.START_NO_EARLIER_THAN,
        ConstraintType.START_ON,
        ConstraintType.MUST_START_ON,
    }
)
_EARLY_FINISH_CONSTRAINTS = frozenset(
    {
        ConstraintType.FINISH_NO_EARLIER_THAN,
        ConstraintType.FINISH_ON,
        ConstraintType.MUST_FINISH_ON,
    }
)
_LATE_START_CONSTRAINTS = frozenset(
    {
        ConstraintType.START_NO_LATER_THAN,
        ConstraintType.START_ON,
        ConstraintType.MUST_START_ON,
    }
)
_LATE_FINISH_CONSTRAINTS = frozenset(
    {
        ConstraintType.FINISH_NO_LATER_THAN,
        ConstraintType.FINISH_ON,
        ConstraintType.MUST_FINISH_ON,
    }
)


def _assert_has_working_days(cal: WorkCalendar) -> None:
    if not cal.work_weekdays and not any(cal.exceptions.values()):
        raise ValueError(f"Calendar {cal.calendar_id!r} has no working days")


def _snap_forward(cal: WorkCalendar, d: date) -> date:
    """Return the earliest working day on or after ``d``."""
    _assert_has_working_days(cal)
    max_ex = max((dt for dt, ok in cal.exceptions.items() if ok), default=None)
    cur = d
    while not cal.is_working(cur):
        if not cal.work_weekdays and (max_ex is None or cur > max_ex):
            raise ValueError(f"Calendar {cal.calendar_id!r} has no working days on/after {d}")
        cur += timedelta(days=1)
    return cur


def _snap_backward(cal: WorkCalendar, d: date) -> date:
    """Return the latest working day on or before ``d``."""
    _assert_has_working_days(cal)
    min_ex = min((dt for dt, ok in cal.exceptions.items() if ok), default=None)
    cur = d
    while not cal.is_working(cur):
        if not cal.work_weekdays and (min_ex is None or cur < min_ex):
            raise ValueError(f"Calendar {cal.calendar_id!r} has no working days on/before {d}")
        cur -= timedelta(days=1)
    return cur


def _add_wd(cal: WorkCalendar, d: date, n: int) -> date:
    """Add ``n`` working days to ``d`` under half-open working-day intervals.

    When ``n >= 0``, ``d`` is first snapped forward to a working day so ``n == 0``
    returns the next working day and ``n > 0`` advances ``n`` working days from it.
    When ``n < 0``, steps backward ``abs(n)`` working days from ``d``.
    """
    _assert_has_working_days(cal)
    if n == 0:
        return _snap_forward(cal, d)

    if n > 0:
        cur = _snap_forward(cal, d)
        max_ex = max((dt for dt, ok in cal.exceptions.items() if ok), default=None)
        remaining = n
        while remaining > 0:
            cur += timedelta(days=1)
            if not cal.work_weekdays and (max_ex is None or cur > max_ex):
                raise ValueError(f"Calendar {cal.calendar_id!r} ran out of working days")
            if cal.is_working(cur):
                remaining -= 1
        return cur

    cur = d
    min_ex = min((dt for dt, ok in cal.exceptions.items() if ok), default=None)
    remaining = -n
    while remaining > 0:
        cur -= timedelta(days=1)
        if not cal.work_weekdays and (min_ex is None or cur < min_ex):
            raise ValueError(f"Calendar {cal.calendar_id!r} ran out of working days")
        if cal.is_working(cur):
            remaining -= 1
    return cur


def _wd_between(cal: WorkCalendar, d1: date, d2: date) -> int:
    """Signed count of working days in the half-open interval ``[d1, d2)``."""
    if d1 == d2:
        return 0
    sign = 1
    start, end = d1, d2
    if start > end:
        sign = -1
        start, end = end, start

    total_days = (end - start).days
    full_weeks, rem_days = divmod(total_days, 7)
    count = full_weeks * len(cal.work_weekdays)
    for offset in range(rem_days):
        if (start + timedelta(days=offset)).weekday() in cal.work_weekdays:
            count += 1

    for ex_date, is_work in cal.exceptions.items():
        if start <= ex_date < end:
            weekday_work = ex_date.weekday() in cal.work_weekdays
            if is_work and not weekday_work:
                count += 1
            elif not is_work and weekday_work:
                count -= 1

    return sign * count


def _resolve_default_calendar(model: ScheduleModel) -> WorkCalendar:
    if model.default_calendar_id in model.calendars:
        return model.calendars[model.default_calendar_id]
    for cal in model.calendars.values():
        if cal.is_default:
            return cal
    for cal in model.calendars.values():
        return cal
    return _FALLBACK_5DAY_CAL


def _resolve_activity_calendar(
    act: Activity,
    model: ScheduleModel,
    default_cal: WorkCalendar,
) -> WorkCalendar:
    if act.calendar_id is not None and act.calendar_id in model.calendars:
        return model.calendars[act.calendar_id]
    return default_cal


def _resolve_lag_calendar(
    rel: Relationship,
    lag_mode: LagCalendar,
    pred_cal: WorkCalendar,
    succ_cal: WorkCalendar,
    default_cal: WorkCalendar,
) -> WorkCalendar:
    if rel.lag_is_elapsed or lag_mode == LagCalendar.twenty_four_hour:
        return _TWENTY_FOUR_HOUR_CAL
    if lag_mode == LagCalendar.predecessor:
        return pred_cal
    if lag_mode == LagCalendar.successor:
        return succ_cal
    return default_cal


def _apply_overrides(
    model: ScheduleModel,
    overrides: Sequence[Override],
) -> tuple[
    dict[str, Activity],
    list[Relationship],
    dict[str, list[tuple[ConstraintType, date]]],
]:
    activities: dict[str, Activity] = dict(model.activities)
    relationships: list[Relationship] = list(model.relationships)
    constraints: dict[str, list[tuple[ConstraintType, date]]] = {}
    for ref, act in activities.items():
        items: list[tuple[ConstraintType, date]] = []
        if act.constraint_date is not None:
            items.append((act.constraint_type, act.constraint_date))
        if act.secondary_constraint_type is not None and act.secondary_constraint_date is not None:
            items.append((act.secondary_constraint_type, act.secondary_constraint_date))
        constraints[ref] = items

    for ov in overrides:
        if ov.kind == "duration_wd":
            if ov.activity_ref is None or ov.activity_ref not in activities:
                raise ValueError(
                    f"Unknown activity_ref in duration_wd override: {ov.activity_ref!r}"
                )
            if not isinstance(ov.value, Decimal):
                raise ValueError(f"duration_wd override requires Decimal value, got {ov.value!r}")
            act = activities[ov.activity_ref]
            activities[ov.activity_ref] = replace(act, remaining_duration_wd=ov.value)

        elif ov.kind == "lag_wd":
            if ov.pred_ref is None or ov.succ_ref is None:
                raise ValueError("lag_wd override requires pred_ref and succ_ref")
            if not isinstance(ov.value, Decimal):
                raise ValueError(f"lag_wd override requires Decimal value, got {ov.value!r}")
            lag_dec = ov.value
            relationships = [
                replace(rel, lag_wd=lag_dec)
                if rel.pred_ref == ov.pred_ref and rel.succ_ref == ov.succ_ref
                else rel
                for rel in relationships
            ]

        elif ov.kind == "finish_no_earlier_than":
            if ov.activity_ref is None or ov.activity_ref not in activities:
                raise ValueError(f"Unknown activity_ref in FNET override: {ov.activity_ref!r}")
            if not isinstance(ov.value, date):
                raise ValueError(
                    f"finish_no_earlier_than override requires date value, got {ov.value!r}"
                )
            existing = [
                pair
                for pair in constraints[ov.activity_ref]
                if pair[0] != ConstraintType.FINISH_NO_EARLIER_THAN
            ]
            existing.append((ConstraintType.FINISH_NO_EARLIER_THAN, ov.value))
            constraints[ov.activity_ref] = existing

        elif ov.kind == "remove_constraint":
            if ov.activity_ref is None or ov.activity_ref not in activities:
                raise ValueError(
                    f"Unknown activity_ref in remove_constraint override: {ov.activity_ref!r}"
                )
            constraints[ov.activity_ref] = []

    return activities, relationships, constraints


def _topological_sort(
    activities: dict[str, Activity],
    relationships: Sequence[Relationship],
) -> tuple[list[str], dict[str, list[Relationship]], dict[str, list[Relationship]]]:
    incoming: dict[str, list[Relationship]] = {ref: [] for ref in activities}
    outgoing: dict[str, list[Relationship]] = {ref: [] for ref in activities}
    in_degree: dict[str, int] = {ref: 0 for ref in activities}

    for rel in relationships:
        if rel.pred_ref not in activities or rel.succ_ref not in activities:
            continue
        outgoing[rel.pred_ref].append(rel)
        incoming[rel.succ_ref].append(rel)
        in_degree[rel.succ_ref] += 1

    heap: list[str] = [ref for ref, deg in in_degree.items() if deg == 0]
    heapq.heapify(heap)
    order: list[str] = []

    while heap:
        ref = heapq.heappop(heap)
        order.append(ref)
        for rel in outgoing[ref]:
            succ = rel.succ_ref
            in_degree[succ] -= 1
            if in_degree[succ] == 0:
                heapq.heappush(heap, succ)

    if len(order) != len(activities):
        raise ValueError("Schedule contains a logic cycle")

    return order, incoming, outgoing


def _activity_duration(act: Activity) -> int:
    if act.actual_finish is not None:
        return 0
    return max(0, round(act.remaining_duration_wd))


def _backward_ls(cal: WorkCalendar, lf_date: date, dur: int) -> date:
    if dur == 0:
        return lf_date
    return _add_wd(cal, lf_date, -dur)


def _computation_id(model: ScheduleModel, overrides: Sequence[Override]) -> str:
    payload = {
        "schedule_version_id": model.schedule_version_id,
        "data_date": model.data_date.isoformat(),
        "lag_calendar": model.lag_calendar.value,
        "progressed_mode": model.progressed_mode.value,
        "total_float_mode": model.total_float_mode.value,
        "overrides": [
            {
                "kind": ov.kind,
                "activity_ref": ov.activity_ref,
                "pred_ref": ov.pred_ref,
                "succ_ref": ov.succ_ref,
                "value": ov.value.isoformat()
                if isinstance(ov.value, date)
                else (str(ov.value) if ov.value is not None else None),
            }
            for ov in overrides
        ],
    }
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:12]
    return f"CPM-REF-{digest}"


def _forward_rel_start_bound(
    rel: Relationship,
    es: dict[str, date],
    ef: dict[str, date],
    succ_cal: WorkCalendar,
    pred_cal: WorkCalendar,
    default_cal: WorkCalendar,
    lag_mode: LagCalendar,
    succ_dur: int,
) -> date:
    """Compute the earliest start date on ``succ_cal`` permitted by ``rel``."""
    lag_cal = _resolve_lag_calendar(rel, lag_mode, pred_cal, succ_cal, default_cal)
    lag = round(rel.lag_wd)
    if rel.type == "FS":
        return _add_wd(succ_cal, _add_wd(lag_cal, ef[rel.pred_ref], lag), 0)
    if rel.type == "SS":
        return _add_wd(succ_cal, _add_wd(lag_cal, es[rel.pred_ref], lag), 0)
    if rel.type == "FF":
        target_ef = _add_wd(lag_cal, ef[rel.pred_ref], lag)
        return _add_wd(succ_cal, target_ef, -succ_dur)
    target_ef = _add_wd(lag_cal, es[rel.pred_ref], lag)
    return _add_wd(succ_cal, target_ef, -succ_dur)


def solve_reference_cpm(
    model: ScheduleModel,
    overrides: Sequence[Override] = (),
) -> CpmResult:
    """Solve deterministic CPM forward/backward pass on ``model`` with optional ``overrides``."""
    activities, relationships, constraints = _apply_overrides(model, overrides)
    topo_order, incoming, outgoing = _topological_sort(activities, relationships)

    default_cal = _resolve_default_calendar(model)
    cals: dict[str, WorkCalendar] = {
        ref: _resolve_activity_calendar(act, model, default_cal) for ref, act in activities.items()
    }
    durs: dict[str, int] = {ref: _activity_duration(act) for ref, act in activities.items()}

    es: dict[str, date] = {}
    ef: dict[str, date] = {}

    # Forward pass
    for ref in topo_order:
        act = activities[ref]
        cal = cals[ref]
        dur = durs[ref]

        if act.actual_finish is not None:
            es[ref] = act.actual_start if act.actual_start is not None else model.data_date
            ef[ref] = act.actual_finish
            continue

        if act.actual_start is not None:
            es[ref] = act.actual_start
            rem_start = _add_wd(cal, max(model.data_date, act.actual_start), 0)
            if model.progressed_mode != ProgressedMode.progress_override:
                for rel in incoming[ref]:
                    bound = _forward_rel_start_bound(
                        rel, es, ef, cal, cals[rel.pred_ref], default_cal, model.lag_calendar, dur
                    )
                    rem_start = max(rem_start, bound)

            for ctype, cdate in constraints[ref]:
                if ctype in _EARLY_FINISH_CONSTRAINTS:
                    rem_start = max(rem_start, _add_wd(cal, cdate, -dur))

            ef[ref] = _add_wd(cal, rem_start, dur)
            continue

        # Unstarted activity
        cur_es = _add_wd(cal, model.data_date, 0)
        for rel in incoming[ref]:
            bound = _forward_rel_start_bound(
                rel, es, ef, cal, cals[rel.pred_ref], default_cal, model.lag_calendar, dur
            )
            cur_es = max(cur_es, bound)

        for ctype, cdate in constraints[ref]:
            if ctype in _EARLY_START_CONSTRAINTS:
                cur_es = max(cur_es, _add_wd(cal, cdate, 0))
            elif ctype in _EARLY_FINISH_CONSTRAINTS:
                cur_es = max(cur_es, _add_wd(cal, cdate, -dur))

        es[ref] = cur_es
        ef[ref] = _add_wd(cal, cur_es, dur)

    # Project finish date
    if model.project_finish_ref in ef:
        finish_ref = model.project_finish_ref
        finish_date = ef[finish_ref]
    elif ef:
        finish_ref, finish_date = max(ef.items(), key=lambda item: (item[1], item[0]))
    else:
        finish_ref = model.project_finish_ref
        finish_date = model.data_date

    ls: dict[str, date] = {}
    lf: dict[str, date] = {}

    # Backward pass
    for ref in reversed(topo_order):
        cal = cals[ref]
        dur = durs[ref]
        cur_lf = finish_date

        for rel in outgoing[ref]:
            succ_act = activities[rel.succ_ref]
            if (
                model.progressed_mode == ProgressedMode.progress_override
                and succ_act.actual_start is not None
                and succ_act.actual_finish is None
            ):
                continue

            lag_cal = _resolve_lag_calendar(
                rel,
                model.lag_calendar,
                cal,
                cals[rel.succ_ref],
                default_cal,
            )
            lag = round(rel.lag_wd)

            if rel.type == "FS":
                target_lf = _add_wd(lag_cal, ls[rel.succ_ref], -lag)
                cur_lf = min(cur_lf, target_lf)
            elif rel.type == "FF":
                target_lf = _add_wd(lag_cal, lf[rel.succ_ref], -lag)
                cur_lf = min(cur_lf, target_lf)
            elif rel.type == "SS":
                target_ls = _add_wd(lag_cal, ls[rel.succ_ref], -lag)
                target_lf = (
                    target_ls if dur == 0 else _add_wd(cal, _snap_backward(cal, target_ls), dur)
                )
                cur_lf = min(cur_lf, target_lf)
            elif rel.type == "SF":
                target_ls = _add_wd(lag_cal, lf[rel.succ_ref], -lag)
                target_lf = (
                    target_ls if dur == 0 else _add_wd(cal, _snap_backward(cal, target_ls), dur)
                )
                cur_lf = min(cur_lf, target_lf)

        for ctype, cdate in constraints[ref]:
            if ctype in _LATE_FINISH_CONSTRAINTS:
                cur_lf = min(cur_lf, cdate)
            elif ctype in _LATE_START_CONSTRAINTS:
                target_lf = cdate if dur == 0 else _add_wd(cal, _snap_backward(cal, cdate), dur)
                cur_lf = min(cur_lf, target_lf)

        lf[ref] = cur_lf
        ls[ref] = _backward_ls(cal, cur_lf, dur)

    total_float_wd: dict[str, int] = {}
    for ref in topo_order:
        cal = cals[ref]
        if model.total_float_mode == TotalFloatMode.finish:
            total_float_wd[ref] = _wd_between(cal, ef[ref], lf[ref])
        elif model.total_float_mode == TotalFloatMode.start:
            total_float_wd[ref] = _wd_between(cal, es[ref], ls[ref])
        else:
            total_float_wd[ref] = min(
                _wd_between(cal, es[ref], ls[ref]),
                _wd_between(cal, ef[ref], lf[ref]),
            )

    return CpmResult(
        computation_id=_computation_id(model, overrides),
        engine="ours",
        es=es,
        ef=ef,
        ls=ls,
        lf=lf,
        total_float_wd=total_float_wd,
        finish_date=finish_date,
        finish_ref=finish_ref,
        driving_paths={},
        options={
            "lag_calendar": model.lag_calendar.value,
            "progressed_mode": model.progressed_mode.value,
            "total_float_mode": model.total_float_mode.value,
            "data_date": model.data_date.isoformat(),
        },
        overrides=tuple(overrides),
    )
