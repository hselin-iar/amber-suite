"""Pure-Python topological CPM forward/backward pass (DOC3 §P.3.2, §P.8)."""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping, Sequence
from datetime import date

from amber.core.contract.tasks.schedule_risk import (
    ConstraintType,
    ProgressedMode,
    TotalFloatMode,
)
from amber.specialists.schedule_risk.domain.calendars import add_workdays, workdays_between
from amber.specialists.schedule_risk.domain.whatif import apply_overrides
from amber.specialists.schedule_risk.ids import computation_id
from amber.specialists.schedule_risk.models import (
    Activity,
    CpmResult,
    Override,
    Relationship,
    ScheduleModel,
    WorkCalendar,
)

__all__ = ["run_cpm"]


def _cal_for(model: ScheduleModel, act: Activity) -> WorkCalendar:
    cid = act.calendar_id or model.default_calendar_id
    return model.calendars.get(cid) or model.calendars[model.default_calendar_id]


def _topo_sort(activities: Mapping[str, Activity], rels: Sequence[Relationship]) -> list[str]:
    in_deg: dict[str, int] = {ref: 0 for ref in activities}
    succs: dict[str, list[str]] = {ref: [] for ref in activities}
    for rel in rels:
        if rel.pred_ref in activities and rel.succ_ref in activities:
            succs[rel.pred_ref].append(rel.succ_ref)
            in_deg[rel.succ_ref] += 1
    queue: deque[str] = deque(sorted(ref for ref, deg in in_deg.items() if deg == 0))
    order: list[str] = []
    while queue:
        cur = queue.popleft()
        order.append(cur)
        for nxt in sorted(succs[cur]):
            in_deg[nxt] -= 1
            if in_deg[nxt] == 0:
                queue.append(nxt)
    if len(order) != len(activities):
        raise ValueError("schedule contains a logic cycle")
    return order


def _dur_wd(act: Activity) -> int:
    if act.actual_finish is not None:
        return 0
    return max(0, round(act.remaining_duration_wd))


def _early_constraint_bounds(
    ctype: ConstraintType | None,
    cdate: date | None,
    cal: WorkCalendar,
    dur: int,
) -> tuple[date | None, date | None]:
    if ctype is None or cdate is None:
        return None, None
    if ctype in (
        ConstraintType.START_NO_EARLIER_THAN,
        ConstraintType.START_ON,
        ConstraintType.MUST_START_ON,
    ):
        return add_workdays(cal, cdate, 0), None
    if ctype in (
        ConstraintType.FINISH_NO_EARLIER_THAN,
        ConstraintType.FINISH_ON,
        ConstraintType.MUST_FINISH_ON,
    ):
        ef_min = add_workdays(cal, cdate, 0)
        return add_workdays(cal, ef_min, -dur), ef_min
    return None, None


def _late_constraint_bounds(
    ctype: ConstraintType | None,
    cdate: date | None,
    cal: WorkCalendar,
    dur: int,
) -> tuple[date | None, date | None]:
    if ctype is None or cdate is None:
        return None, None
    if ctype in (
        ConstraintType.START_NO_LATER_THAN,
        ConstraintType.START_ON,
        ConstraintType.MUST_START_ON,
    ):
        ls_max = cdate
        return ls_max, add_workdays(cal, ls_max, dur)
    if ctype in (
        ConstraintType.FINISH_NO_LATER_THAN,
        ConstraintType.FINISH_ON,
        ConstraintType.MUST_FINISH_ON,
    ):
        lf_max = cdate
        return add_workdays(cal, lf_max, -dur), lf_max
    return None, None


def _driving_paths(
    order: Sequence[str],
    preds_of: Mapping[str, list[Relationship]],
    es: Mapping[str, date],
    ef: Mapping[str, date],
    total_float: Mapping[str, int],
    model: ScheduleModel,
    limit: int = 3,
) -> dict[str, tuple[tuple[str, ...], ...]]:
    """Compute up to `limit` driving predecessor chains to each zero-float activity."""
    chains: dict[str, tuple[tuple[str, ...], ...]] = {}
    for ref in order:
        if total_float[ref] != 0:
            continue
        act = model.activities[ref]
        cal = _cal_for(model, act)
        tight_preds: list[str] = []
        for rel in preds_of[ref]:
            if rel.pred_ref not in model.activities or total_float[rel.pred_ref] != 0:
                continue
            lag = round(rel.lag_wd)
            if (
                (rel.type == "FS" and add_workdays(cal, ef[rel.pred_ref], lag) == es[ref])
                or (rel.type == "SS" and add_workdays(cal, es[rel.pred_ref], lag) == es[ref])
                or (rel.type == "FF" and add_workdays(cal, ef[rel.pred_ref], lag) == ef[ref])
                or (rel.type == "SF" and add_workdays(cal, es[rel.pred_ref], lag) == ef[ref])
            ):
                tight_preds.append(rel.pred_ref)
        if not tight_preds:
            chains[ref] = ((ref,),)
        else:
            built: list[tuple[str, ...]] = []
            for pred in sorted(tight_preds):
                for path in chains.get(pred, ((pred,),)):
                    built.append((*path, ref))
                    if len(built) >= limit:
                        break
                if len(built) >= limit:
                    break
            chains[ref] = tuple(built)
    return chains


def run_cpm(
    model: ScheduleModel,
    overrides: Sequence[Override] = (),
    options: Mapping[str, str] | None = None,
) -> CpmResult:
    """Execute forward and backward CPM pass over `model` with optional `overrides`."""
    working = apply_overrides(model, overrides)
    order = _topo_sort(working.activities, working.relationships)

    preds_of: dict[str, list[Relationship]] = {ref: [] for ref in working.activities}
    succs_of: dict[str, list[Relationship]] = {ref: [] for ref in working.activities}
    for rel in working.relationships:
        if rel.pred_ref in working.activities and rel.succ_ref in working.activities:
            preds_of[rel.succ_ref].append(rel)
            succs_of[rel.pred_ref].append(rel)

    project_cal = working.calendars[working.default_calendar_id]
    dd_snap = add_workdays(project_cal, working.data_date, 0)

    es: dict[str, date] = {}
    ef: dict[str, date] = {}

    for ref in order:
        act = working.activities[ref]
        cal = _cal_for(working, act)
        dur = _dur_wd(act)

        if act.actual_finish is not None:
            es[ref] = act.actual_start or working.data_date
            ef[ref] = act.actual_finish
            continue

        in_progress = act.actual_start is not None
        if in_progress and act.actual_start is not None:
            rem_start = max(add_workdays(cal, working.data_date, 0), act.actual_start)
            cur_es = act.actual_start
            cur_ef = add_workdays(cal, rem_start, dur)
            if working.progressed_mode == ProgressedMode.retained_logic:
                for rel in preds_of[ref]:
                    lag = round(rel.lag_wd)
                    p_es, p_ef = es[rel.pred_ref], ef[rel.pred_ref]
                    if rel.type == "FS":
                        rem_start = max(rem_start, add_workdays(cal, p_ef, lag))
                        cur_ef = max(cur_ef, add_workdays(cal, rem_start, dur))
                    elif rel.type == "SS":
                        rem_start = max(rem_start, add_workdays(cal, p_es, lag))
                        cur_ef = max(cur_ef, add_workdays(cal, rem_start, dur))
                    elif rel.type == "FF":
                        cur_ef = max(cur_ef, add_workdays(cal, p_ef, lag))
                    elif rel.type == "SF":
                        cur_ef = max(cur_ef, add_workdays(cal, p_es, lag))
            es[ref] = cur_es
            ef[ref] = max(cur_ef, working.data_date)
            continue

        cur_es = max(add_workdays(cal, working.data_date, 0), dd_snap)
        cur_ef = add_workdays(cal, cur_es, dur)
        for rel in preds_of[ref]:
            lag = round(rel.lag_wd)
            p_es, p_ef = es[rel.pred_ref], ef[rel.pred_ref]
            if rel.type == "FS":
                bound_es = add_workdays(cal, p_ef, lag)
                if bound_es > cur_es:
                    cur_es = bound_es
            elif rel.type == "SS":
                bound_es = add_workdays(cal, p_es, lag)
                if bound_es > cur_es:
                    cur_es = bound_es
            elif rel.type == "FF":
                bound_ef = add_workdays(cal, p_ef, lag)
                bound_es = add_workdays(cal, bound_ef, -dur)
                if bound_es > cur_es:
                    cur_es = bound_es
            elif rel.type == "SF":
                bound_ef = add_workdays(cal, p_es, lag)
                bound_es = add_workdays(cal, bound_ef, -dur)
                if bound_es > cur_es:
                    cur_es = bound_es

        for ctype, cdate in (
            (act.constraint_type, act.constraint_date),
            (act.secondary_constraint_type, act.secondary_constraint_date),
        ):
            c_es, c_ef = _early_constraint_bounds(ctype, cdate, cal, dur)
            if c_es is not None and c_es > cur_es:
                cur_es = c_es
            if c_ef is not None:
                needed_es = add_workdays(cal, c_ef, -dur)
                if needed_es > cur_es:
                    cur_es = needed_es

        cur_es = add_workdays(cal, cur_es, 0)
        cur_ef = add_workdays(cal, cur_es, dur)
        es[ref] = cur_es
        ef[ref] = cur_ef

    if not working.activities:
        finish_ref = working.project_finish_ref
        finish_date = working.data_date
    elif working.project_finish_ref in ef:
        finish_ref = working.project_finish_ref
        finish_date = ef[finish_ref]
    else:
        finish_ref = max(ef, key=lambda r: (ef[r], r))
        finish_date = ef[finish_ref]

    ls: dict[str, date] = {}
    lf: dict[str, date] = {}
    for ref in reversed(order):
        act = working.activities[ref]
        cal = _cal_for(working, act)
        dur = _dur_wd(act)
        if act.actual_finish is not None:
            ls[ref] = es[ref]
            lf[ref] = ef[ref]
            continue

        cur_lf = finish_date
        cur_ls = add_workdays(cal, cur_lf, -dur)

        for rel in succs_of[ref]:
            if (
                working.progressed_mode == ProgressedMode.progress_override
                and working.activities[rel.succ_ref].actual_start is not None
                and working.activities[rel.succ_ref].actual_finish is None
            ):
                continue
            lag = round(rel.lag_wd)
            s_ls, s_lf = ls[rel.succ_ref], lf[rel.succ_ref]
            if rel.type == "FS":
                bound_lf = add_workdays(cal, s_ls, -lag)
                if bound_lf < cur_lf:
                    cur_lf = bound_lf
                    cur_ls = add_workdays(cal, cur_lf, -dur)
            elif rel.type == "SS":
                bound_ls = add_workdays(cal, s_ls, -lag)
                if bound_ls < cur_ls:
                    cur_ls = bound_ls
                    cur_lf = add_workdays(cal, cur_ls, dur)
            elif rel.type == "FF":
                bound_lf = add_workdays(cal, s_lf, -lag)
                if bound_lf < cur_lf:
                    cur_lf = bound_lf
                    cur_ls = add_workdays(cal, cur_lf, -dur)
            elif rel.type == "SF":
                bound_ls = add_workdays(cal, s_lf, -lag)
                if bound_ls < cur_ls:
                    cur_ls = bound_ls
                    cur_lf = add_workdays(cal, cur_ls, dur)

        for ctype, cdate in (
            (act.constraint_type, act.constraint_date),
            (act.secondary_constraint_type, act.secondary_constraint_date),
        ):
            c_ls, c_lf = _late_constraint_bounds(ctype, cdate, cal, dur)
            if c_lf is not None and c_lf < cur_lf:
                cur_lf = c_lf
                cur_ls = add_workdays(cal, cur_lf, -dur)
            if c_ls is not None and c_ls < cur_ls:
                cur_ls = c_ls
                cur_lf = add_workdays(cal, cur_ls, dur)

        ls[ref] = cur_ls
        lf[ref] = cur_lf

    total_float: dict[str, int] = {}
    for ref in order:
        act = working.activities[ref]
        cal = _cal_for(working, act)
        if act.actual_finish is not None:
            total_float[ref] = 0
            continue
        fin_tf = workdays_between(cal, ef[ref], lf[ref])
        str_tf = workdays_between(cal, es[ref], ls[ref])
        if working.total_float_mode == TotalFloatMode.finish:
            total_float[ref] = fin_tf
        elif working.total_float_mode == TotalFloatMode.start:
            total_float[ref] = str_tf
        else:
            total_float[ref] = min(fin_tf, str_tf)

    opts = {
        "progressed_mode": working.progressed_mode.value,
        "total_float_mode": working.total_float_mode.value,
        "lag_calendar": working.lag_calendar.value,
        **(dict(options) if options else {}),
    }
    comp_id = computation_id(
        "CPM-",
        working.schedule_version_id,
        [(ov.kind, ov.activity_ref, ov.pred_ref, ov.succ_ref, str(ov.value)) for ov in overrides],
        sorted(opts.items()),
    )
    paths = _driving_paths(order, preds_of, es, ef, total_float, working)
    return CpmResult(
        computation_id=comp_id,
        engine="ours",
        es=es,
        ef=ef,
        ls=ls,
        lf=lf,
        total_float_wd=total_float,
        finish_date=finish_date,
        finish_ref=finish_ref,
        driving_paths=paths,
        options=opts,
        overrides=tuple(overrides),
    )
