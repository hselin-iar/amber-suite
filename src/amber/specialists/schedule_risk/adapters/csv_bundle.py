"""CSV schedule bundle adapter built on raw_tables (DOC3 §P.13 row 5)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal, cast

from amber.core.contract.tasks.schedule_risk import ConstraintType
from amber.specialists.schedule_risk.adapters.field_maps import (
    map_progressed_mode,
    map_total_float_mode,
    map_xer_lag_calendar,
)
from amber.specialists.schedule_risk.adapters.raw_tables import read_csv_raw_tables
from amber.specialists.schedule_risk.domain.calendars import default_calendar
from amber.specialists.schedule_risk.domain.lag import lag_to_working_days
from amber.specialists.schedule_risk.models import (
    Activity,
    Relationship,
    RowRef,
    ScheduleModel,
    WorkCalendar,
)

__all__ = ["read_csv_bundle"]


def _parse_date(raw: str | None) -> date | None:
    if not raw or not raw.strip():
        return None
    return date.fromisoformat(raw.strip()[:10])


def read_csv_bundle(
    source: Path | dict[str, str],
    *,
    document_id: str,
    document_version_hash: str,
    schedule_version_id: str | None = None,
) -> ScheduleModel:
    """Parse a CSV schedule bundle (project/calendars/activities/relationships CSV files)."""
    tables = read_csv_raw_tables(source)
    proj_rows = tables.get("project", [])
    proj = proj_rows[0].fields if proj_rows else {}
    data_date = _parse_date(proj.get("data_date"))
    if data_date is None:
        raise ValueError("CSV project.csv missing data_date (SR-1)")

    calendars: dict[str, WorkCalendar] = {}
    default_cal_id = ""
    for row in tables.get("calendars", []):
        f = row.fields
        cid = f["calendar_id"]
        days = frozenset(int(x) for x in f.get("work_weekdays", "0|1|2|3|4").split("|") if x)
        is_def = f.get("is_default", "").lower() in ("true", "1", "yes")
        cal = WorkCalendar(
            calendar_id=cid,
            name=f.get("name") or cid,
            work_weekdays=days,
            hours_per_day=Decimal(f.get("hours_per_day") or "8"),
            exceptions={},
            is_default=is_def,
        )
        calendars[cid] = cal
        if is_def or not default_cal_id:
            default_cal_id = cid
    if not calendars:
        fallback = default_calendar()
        calendars[fallback.calendar_id] = fallback
        default_cal_id = fallback.calendar_id

    activities: dict[str, Activity] = {}
    for row in tables.get("activities", []):
        f = row.fields
        ref = f["activity_ref"]
        ctype_raw = f.get("constraint_type") or "AS_SOON_AS_POSSIBLE"
        atype = cast(
            Literal["task", "start_milestone", "finish_milestone", "loe", "wbs_summary"],
            f.get("activity_type") or "task",
        )
        activities[ref] = Activity(
            activity_ref=ref,
            uid=f.get("uid") or ref,
            code=f.get("code") or ref,
            name=f.get("name") or ref,
            wbs_path=f.get("wbs_path") or "",
            activity_type=atype,
            calendar_id=f.get("calendar_id") or default_cal_id,
            original_duration_wd=Decimal(f.get("original_duration_wd") or "0"),
            remaining_duration_wd=Decimal(
                f.get("remaining_duration_wd") or f.get("original_duration_wd") or "0"
            ),
            actual_start=_parse_date(f.get("actual_start")),
            actual_finish=_parse_date(f.get("actual_finish")),
            constraint_type=ConstraintType(ctype_raw),
            constraint_date=_parse_date(f.get("constraint_date")),
            secondary_constraint_type=None,
            secondary_constraint_date=None,
            file_es=_parse_date(f.get("file_es")),
            file_ef=_parse_date(f.get("file_ef")),
            file_ls=_parse_date(f.get("file_ls")),
            file_lf=_parse_date(f.get("file_lf")),
            file_total_float_wd=(
                Decimal(f["file_total_float_wd"]) if f.get("file_total_float_wd") else None
            ),
            baseline_start=_parse_date(f.get("baseline_start")),
            baseline_finish=_parse_date(f.get("baseline_finish")),
            notes_text=f.get("notes_text") or "",
            row=RowRef(
                table="activities",
                row_key=ref,
                ordinal=row.ordinal,
                field_cols=row.field_cols,
            ),
        )

    lag_cal = map_xer_lag_calendar(proj.get("lag_calendar"))
    proj_cal = calendars[default_cal_id]
    relationships: list[Relationship] = []
    for row in tables.get("relationships", []):
        f = row.fields
        pred_ref = f["pred_ref"]
        succ_ref = f["succ_ref"]
        rtype = cast(Literal["FS", "SS", "FF", "SF"], f.get("type") or "FS")
        lag_raw = Decimal(f.get("lag_raw") or "0")
        lag_unit = f.get("lag_raw_unit") or "wd"
        pred_cal = calendars.get(
            activities[pred_ref].calendar_id or default_cal_id
            if pred_ref in activities
            else default_cal_id,
            proj_cal,
        )
        succ_cal = calendars.get(
            activities[succ_ref].calendar_id or default_cal_id
            if succ_ref in activities
            else default_cal_id,
            proj_cal,
        )
        lag_wd, is_pct = lag_to_working_days(
            lag_raw, lag_unit, lag_cal, pred_cal, succ_cal, proj_cal
        )
        relationships.append(
            Relationship(
                pred_ref=pred_ref,
                succ_ref=succ_ref,
                type=rtype,
                lag_raw=lag_raw,
                lag_raw_unit=lag_unit,
                lag_wd=lag_wd,
                lag_is_elapsed=False,
                lag_is_percent=is_pct,
                row=RowRef(
                    table="relationships",
                    row_key=f"{pred_ref}->{succ_ref}",
                    ordinal=row.ordinal,
                    field_cols=row.field_cols,
                ),
            )
        )

    finish_ref = proj.get("project_finish_ref") or (
        sorted(activities)[-1] if activities else "FINISH"
    )
    return ScheduleModel(
        schedule_version_id=schedule_version_id or f"SV-{document_version_hash[:12]}",
        document_id=document_id,
        document_version_hash=document_version_hash,
        format="CSV",
        reader="csv",
        mpxj_version=None,
        project_short_name=proj.get("project_short_name"),
        data_date=data_date,
        project_finish_ref=finish_ref,
        baseline_present=any(a.baseline_finish is not None for a in activities.values()),
        lag_calendar=lag_cal,
        progressed_mode=map_progressed_mode(proj.get("progressed_mode")),
        total_float_mode=map_total_float_mode(proj.get("total_float_mode")),
        activities=activities,
        relationships=tuple(relationships),
        calendars=calendars,
        default_calendar_id=default_cal_id,
        parse_warnings=(),
        raw_row_counts={name: len(rows) for name, rows in tables.items()},
    )
