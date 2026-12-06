"""MPXJ schedule reader via the single JVM adapter (DOC3 §P.13 row 5)."""
# pyright: reportUnknownVariableType=false, reportUnknownMemberType=false, reportUnknownArgumentType=false, reportMissingImports=false

from __future__ import annotations

import importlib.metadata
import time
from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, cast

from amber.core.contract.tasks.schedule_risk import (
    ConstraintType,
    LagCalendar,
    ScheduleFormat,
    TotalFloatMode,
)
from amber.specialists.schedule_risk.adapters.field_maps import (
    classify_mspdi_milestones,
    map_progressed_mode,
    map_xer_activity_type,
    map_xer_lag_calendar,
)
from amber.specialists.schedule_risk.adapters.jvm import ensure_jvm
from amber.specialists.schedule_risk.adapters.raw_tables import (
    read_mspdi_raw_tables,
    read_xer_raw_tables,
)
from amber.specialists.schedule_risk.domain.calendars import default_calendar
from amber.specialists.schedule_risk.domain.lag import lag_to_working_days
from amber.specialists.schedule_risk.models import (
    Activity,
    Relationship,
    RowRef,
    ScheduleModel,
    WorkCalendar,
)

__all__ = ["check_reader_agreement", "last_read_seconds", "read_schedule_mpxj"]

_state: dict[str, float | None] = {"last_read_seconds": None}


def last_read_seconds() -> float | None:
    """Return wall-clock seconds of the most recent MPXJ file read."""
    return _state["last_read_seconds"]


def _to_date(java_temporal: Any) -> date | None:
    if java_temporal is None:
        return None
    text = str(java_temporal)
    if len(text) >= 10 and text[4] == "-" and text[7] == "-":
        return date.fromisoformat(text[:10])
    return None


def _unit_name(junit: Any) -> str:
    if junit is None:
        return ""
    raw = junit.name() if hasattr(junit, "name") else junit
    return str(raw).upper()


def _duration_wd(dur: Any, hours_per_day: Decimal) -> Decimal:
    if dur is None:
        return Decimal("0")
    raw_val = Decimal(str(dur.getDuration()))
    units = _unit_name(dur.getUnits())
    if "HOUR" in units or units == "H":
        return raw_val / hours_per_day
    if "MIN" in units or units == "M":
        return raw_val / (hours_per_day * Decimal("60"))
    if "WEEK" in units or units == "W":
        return raw_val * Decimal("5")
    return raw_val


def _map_mpxj_constraint(ctype: Any) -> ConstraintType:
    if ctype is None:
        return ConstraintType.AS_SOON_AS_POSSIBLE
    name = str(ctype.name() if hasattr(ctype, "name") else ctype).strip().replace(" ", "_").upper()
    for member in ConstraintType:
        if member.value == name:
            return member
    return ConstraintType.AS_SOON_AS_POSSIBLE


def check_reader_agreement(
    raw_row_counts: Mapping[str, int],
    *,
    activity_count: int,
    rel_count: int,
) -> bool:
    """Compare raw_tables row counts against MPXJ-parsed counts."""
    if not raw_row_counts:
        return True
    if "TASK" in raw_row_counts:
        return (
            raw_row_counts["TASK"] == activity_count
            and raw_row_counts.get("TASKPRED", 0) == rel_count
        )
    if "Task" in raw_row_counts:
        return (
            raw_row_counts["Task"] == activity_count
            and raw_row_counts.get("PredecessorLink", 0) == rel_count
        )
    return True


def read_schedule_mpxj(
    path: str | Path,
    *,
    document_id: str,
    document_version_hash: str,
    fmt: ScheduleFormat,
    schedule_version_id: str | None = None,
) -> ScheduleModel:
    """Parse XER, MSPDI, PMXML, or MPP via MPXJ and record raw-table agreement."""
    file_path = Path(path)
    ensure_jvm()
    from org.mpxj.reader import UniversalProjectReader  # type: ignore[import-not-found]

    t0 = time.perf_counter()
    reader = UniversalProjectReader()
    project = reader.read(str(file_path))
    _state["last_read_seconds"] = time.perf_counter() - t0
    if project is None:
        raise ValueError(f"MPXJ could not read schedule file: {file_path}")

    raw_counts: dict[str, int] = {}
    raw_task_types: dict[str, str] = {}
    if fmt == "XER":
        tables = read_xer_raw_tables(file_path.read_text(encoding="utf-8", errors="replace"))
        raw_counts = {k: len(v) for k, v in tables.items()}
        for row in tables.get("TASK", ()):
            tid = row.fields.get("task_id", "")
            ttype = row.fields.get("task_type", "")
            if tid and ttype:
                raw_task_types[tid] = ttype
    elif fmt == "MSPDI":
        tables = read_mspdi_raw_tables(file_path.read_text(encoding="utf-8", errors="replace"))
        raw_counts = {k: len(v) for k, v in tables.items()}

    props = project.getProjectProperties()
    data_date = (
        _to_date(props.getStatusDate())
        or _to_date(props.getCurrentDate())
        or _to_date(props.getStartDate())
    )
    if data_date is None:
        raise ValueError("MPXJ project missing StatusDate / StartDate (SR-1)")

    mins_per_day = Decimal(str(props.getMinutesPerDay() or 480))
    hours_per_day = mins_per_day / Decimal("60")

    calendars: dict[str, WorkCalendar] = {}
    default_cal = project.getDefaultCalendar()
    default_cal_id = str(default_cal.getUniqueID()) if default_cal is not None else ""
    for jcal in project.getCalendars():
        cid = str(jcal.getUniqueID())
        calendars[cid] = WorkCalendar(
            calendar_id=cid,
            name=str(jcal.getName() or cid),
            work_weekdays=frozenset({0, 1, 2, 3, 4}),
            hours_per_day=hours_per_day if hours_per_day > 0 else Decimal("8"),
            exceptions={},
            is_default=(cid == default_cal_id),
        )
    if not calendars:
        fb = default_calendar()
        calendars[fb.calendar_id] = fb
        default_cal_id = fb.calendar_id
    elif default_cal_id not in calendars:
        default_cal_id = next(iter(calendars))

    activities: dict[str, Activity] = {}
    uid_to_ref: dict[str, str] = {}
    raw_tasks = list(project.getTasks())
    ordinal = 0
    for jtask in raw_tasks:
        uid = str(jtask.getUniqueID())
        if bool(jtask.getSummary()) and (uid == "0" or fmt == "XER"):
            continue
        ordinal += 1
        code = str(jtask.getActivityID() or jtask.getID() or uid)
        ref = code if fmt == "XER" else uid
        cal_obj = jtask.getCalendar()
        cid = str(cal_obj.getUniqueID()) if cal_obj is not None else default_cal_id
        cal = calendars.get(cid, calendars[default_cal_id])
        is_mile = bool(jtask.getMilestone())
        is_summary = bool(jtask.getSummary())
        if fmt == "XER" and uid in raw_task_types:
            atype = map_xer_activity_type(raw_task_types[uid])
        else:
            atype = "wbs_summary" if is_summary else ("finish_milestone" if is_mile else "task")
        activities[ref] = Activity(
            activity_ref=ref,
            uid=uid,
            code=code,
            name=str(jtask.getName() or ref),
            wbs_path=str(jtask.getWBS() or ""),
            activity_type=atype,
            calendar_id=cal.calendar_id,
            original_duration_wd=_duration_wd(jtask.getDuration(), cal.hours_per_day),
            remaining_duration_wd=_duration_wd(
                jtask.getRemainingDuration() or jtask.getDuration(), cal.hours_per_day
            ),
            actual_start=_to_date(jtask.getActualStart()),
            actual_finish=_to_date(jtask.getActualFinish()),
            constraint_type=_map_mpxj_constraint(jtask.getConstraintType()),
            constraint_date=_to_date(jtask.getConstraintDate()),
            secondary_constraint_type=_map_mpxj_constraint(jtask.getSecondaryConstraintType())
            if jtask.getSecondaryConstraintType() is not None
            else None,
            secondary_constraint_date=_to_date(jtask.getSecondaryConstraintDate()),
            file_es=_to_date(jtask.getEarlyStart()),
            file_ef=_to_date(jtask.getEarlyFinish()),
            file_ls=_to_date(jtask.getLateStart()),
            file_lf=_to_date(jtask.getLateFinish()),
            file_total_float_wd=(
                _duration_wd(jtask.getTotalSlack(), cal.hours_per_day)
                if jtask.getTotalSlack() is not None
                else None
            ),
            baseline_start=_to_date(jtask.getBaselineStart()),
            baseline_finish=_to_date(jtask.getBaselineFinish()),
            notes_text=str(jtask.getNotes() or ""),
            row=RowRef(
                table="TASK" if fmt == "XER" else "Task",
                row_key=uid,
                ordinal=ordinal,
                field_cols={"uid": 1, "code": 2, "name": 3},
            ),
        )
        uid_to_ref[uid] = ref

    lag_cal = map_xer_lag_calendar(str(props.getRelationshipLagCalendar() or ""))
    proj_cal = calendars[default_cal_id]
    relationships: list[Relationship] = []
    rel_ord = 0
    for jtask in raw_tasks:
        succ_uid = str(jtask.getUniqueID())
        succ_ref = uid_to_ref.get(succ_uid)
        if not succ_ref:
            continue
        for jrel in jtask.getPredecessors():
            pred_task = jrel.getPredecessorTask()
            if pred_task is None:
                continue
            pred_ref = uid_to_ref.get(str(pred_task.getUniqueID()))
            if not pred_ref:
                continue
            rel_ord += 1
            rtype = cast(Literal["FS", "SS", "FF", "SF"], str(jrel.getType() or "FS")[:2])
            jlag = jrel.getLag()
            lag_wd = _duration_wd(jlag, proj_cal.hours_per_day)
            raw_lag = Decimal(str(jlag.getDuration())) if jlag is not None else Decimal("0")
            lag_unit = _unit_name(jlag.getUnits()) if jlag is not None else "DAYS"
            is_pct_unit = "PERCENT" in lag_unit or "PCT" in lag_unit or lag_unit == "%"
            _, is_pct = lag_to_working_days(
                Decimal("0") if jlag is None else raw_lag,
                "percent" if is_pct_unit else "wd",
                lag_cal,
                proj_cal,
                proj_cal,
                proj_cal,
                pred_duration_wd=activities[pred_ref].original_duration_wd,
            )
            relationships.append(
                Relationship(
                    pred_ref=pred_ref,
                    succ_ref=succ_ref,
                    type=rtype,
                    lag_raw=raw_lag,
                    lag_raw_unit=str(jlag.getUnits()) if jlag is not None else "wd",
                    lag_wd=lag_wd,
                    lag_is_elapsed=(lag_cal == LagCalendar.twenty_four_hour),
                    lag_is_percent=is_pct,
                    row=RowRef(
                        table="TASKPRED" if fmt == "XER" else "PredecessorLink",
                        row_key=f"{pred_ref}->{succ_ref}",
                        ordinal=rel_ord,
                        field_cols={"pred_ref": 1, "succ_ref": 2, "type": 3},
                    ),
                )
            )

    if fmt == "MSPDI":
        classify_mspdi_milestones(activities, relationships)
    has_succ = {r.pred_ref for r in relationships}
    terminal = [
        ref
        for ref, act in activities.items()
        if ref not in has_succ and act.activity_type not in ("loe", "wbs_summary")
    ]
    milestones = [ref for ref in terminal if activities[ref].activity_type == "finish_milestone"]
    candidates = milestones or terminal or sorted(activities)
    finish_ref = sorted(candidates)[-1] if candidates else "FINISH"
    agreement = check_reader_agreement(
        raw_counts, activity_count=len(activities), rel_count=len(relationships)
    )
    mpxj_ver = importlib.metadata.version("mpxj")
    return ScheduleModel(
        schedule_version_id=schedule_version_id or f"SV-{document_version_hash[:12]}",
        document_id=document_id,
        document_version_hash=document_version_hash,
        format=fmt,
        reader="mpxj",
        mpxj_version=mpxj_ver,
        project_short_name=str(props.getName() or props.getProjectTitle() or "") or None,
        data_date=data_date,
        project_finish_ref=finish_ref,
        baseline_present=any(a.baseline_finish is not None for a in activities.values()),
        lag_calendar=lag_cal,
        progressed_mode=map_progressed_mode(str(props.getSchedulingProgressedActivities() or "")),
        total_float_mode=TotalFloatMode.finish,
        activities=activities,
        relationships=tuple(relationships),
        calendars=calendars,
        default_calendar_id=default_cal_id,
        parse_warnings=(),
        raw_row_counts=raw_counts,
        reader_agreement=agreement,
    )
