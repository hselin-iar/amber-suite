"""Independent pure-Python raw-table readers for XER, MSPDI XML, and CSV (no MPXJ/JPype)."""

from __future__ import annotations

import csv
import io
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from amber.core.contract.tasks.schedule_risk import (
    LagCalendar,
    ProgressedMode,
    ScheduleFormat,
    TotalFloatMode,
)
from amber.specialists.schedule_risk.adapters.field_maps import (
    classify_mspdi_milestones,
    map_mspdi_constraint,
    map_mspdi_rel_type,
    map_progressed_mode,
    map_total_float_mode,
    map_xer_activity_type,
    map_xer_constraint,
    map_xer_lag_calendar,
    map_xer_rel_type,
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

__all__ = [
    "RawTableRow",
    "parse_mspdi_to_model",
    "parse_xer_to_model",
    "read_csv_raw_tables",
    "read_mspdi_raw_tables",
    "read_xer_raw_tables",
]


@dataclass(frozen=True)
class RawTableRow:
    table: str
    ordinal: int
    fields: dict[str, str]
    field_cols: dict[str, int]


def _parse_date(raw: str | None) -> date | None:
    if not raw:
        return None
    text = raw.strip()
    if not text:
        return None
    return date.fromisoformat(text[:10])


def _parse_iso_duration_hours(raw: str | None) -> Decimal:
    if not raw:
        return Decimal("0")
    match = re.fullmatch(
        r"P(?:(?P<days>\d+)D)?(?:T(?:(?P<hours>\d+)H)?(?:(?P<mins>\d+)M)?(?:(?P<secs>\d+)S)?)?",
        raw.strip(),
    )
    if not match:
        return Decimal("0")
    days = Decimal(match.group("days") or "0")
    hours = Decimal(match.group("hours") or "0")
    mins = Decimal(match.group("mins") or "0")
    secs = Decimal(match.group("secs") or "0")
    return days * Decimal("24") + hours + mins / Decimal("60") + secs / Decimal("3600")


def read_xer_raw_tables(text: str) -> dict[str, list[RawTableRow]]:
    """Parse Primavera P6 `%T/%F/%R` lines into raw rows with 1-based ordinals and column maps."""
    tables: dict[str, list[RawTableRow]] = {}
    current_table: str | None = None
    headers: list[str] = []
    field_cols: dict[str, int] = {}
    for line in text.splitlines():
        if not line:
            continue
        parts = line.split("\t")
        tag = parts[0]
        if tag == "%T" and len(parts) > 1:
            current_table = parts[1].strip()
            tables.setdefault(current_table, [])
            headers = []
            field_cols = {}
        elif tag == "%F" and current_table is not None:
            headers = [h.strip() for h in parts[1:]]
            field_cols = {name: idx + 1 for idx, name in enumerate(headers)}
        elif tag == "%R" and current_table is not None and headers:
            values = parts[1:]
            row_dict = {
                name: (values[idx] if idx < len(values) else "") for idx, name in enumerate(headers)
            }
            ordinal = len(tables[current_table]) + 1
            tables[current_table].append(
                RawTableRow(
                    table=current_table,
                    ordinal=ordinal,
                    fields=row_dict,
                    field_cols=dict(field_cols),
                )
            )
    return tables


def read_mspdi_raw_tables(xml_text: str) -> dict[str, list[RawTableRow]]:
    """Parse Microsoft Project MSPDI XML into raw `Task`, `PredecessorLink`, `Calendar` rows."""
    root = ET.fromstring(xml_text)

    def _strip_ns(tag: str) -> str:
        return tag.split("}", 1)[-1]

    def _child_fields(elem: ET.Element) -> tuple[dict[str, str], dict[str, int]]:
        fields: dict[str, str] = {}
        cols: dict[str, int] = {}
        idx = 1
        for child in elem:
            name = _strip_ns(child.tag)
            if list(child):
                continue
            fields[name] = (child.text or "").strip()
            cols[name] = idx
            idx += 1
        return fields, cols

    tables: dict[str, list[RawTableRow]] = {
        "Project": [],
        "Calendar": [],
        "Task": [],
        "PredecessorLink": [],
    }
    proj_fields, proj_cols = _child_fields(root)
    tables["Project"].append(RawTableRow("Project", 1, proj_fields, proj_cols))

    for elem in root.iter():
        tag = _strip_ns(elem.tag)
        if tag == "Calendar":
            fields, cols = _child_fields(elem)
            tables["Calendar"].append(
                RawTableRow("Calendar", len(tables["Calendar"]) + 1, fields, cols)
            )
        elif tag == "Task":
            fields, cols = _child_fields(elem)
            if fields.get("Summary") == "1" and fields.get("UID") == "0":
                continue
            ordinal = len(tables["Task"]) + 1
            tables["Task"].append(RawTableRow("Task", ordinal, fields, cols))
            succ_uid = fields.get("UID", "")
            for sub in elem:
                if _strip_ns(sub.tag) == "PredecessorLink":
                    p_fields, p_cols = _child_fields(sub)
                    p_fields["SuccessorUID"] = succ_uid
                    tables["PredecessorLink"].append(
                        RawTableRow(
                            "PredecessorLink",
                            len(tables["PredecessorLink"]) + 1,
                            p_fields,
                            p_cols,
                        )
                    )
    return tables


def read_csv_raw_tables(source: Path | dict[str, str]) -> dict[str, list[RawTableRow]]:
    """Read CSV schedule bundle tables from a directory or filename->CSV mapping."""
    tables: dict[str, list[RawTableRow]] = {}
    for stem in ("project", "calendars", "activities", "relationships"):
        if isinstance(source, Path):
            path = source / f"{stem}.csv"
            if not path.exists():
                tables[stem] = []
                continue
            content = path.read_text(encoding="utf-8")
        else:
            content = source.get(f"{stem}.csv", source.get(stem, ""))
            if not content:
                tables[stem] = []
                continue
        reader = csv.DictReader(io.StringIO(content))
        fieldnames = list(reader.fieldnames or ())
        cols = {name: idx + 1 for idx, name in enumerate(fieldnames)}
        rows: list[RawTableRow] = []
        for idx, raw_row in enumerate(reader, start=1):
            cleaned = {k: (v or "").strip() for k, v in raw_row.items() if k is not None}
            rows.append(RawTableRow(stem, idx, cleaned, cols))
        tables[stem] = rows
    return tables


def parse_xer_to_model(
    text: str,
    *,
    document_id: str,
    document_version_hash: str,
    schedule_version_id: str | None = None,
    project_selector: str | None = None,
) -> ScheduleModel:
    """Build a `ScheduleModel` from raw XER tables without MPXJ."""
    tables = read_xer_raw_tables(text)
    projects = tables.get("PROJECT", [])
    chosen_proj = projects[0].fields if projects else {}
    if project_selector:
        for row in projects:
            if row.fields.get("proj_short_name") == project_selector:
                chosen_proj = row.fields
                break
    proj_id = chosen_proj.get("proj_id")
    data_date = _parse_date(chosen_proj.get("last_recalc_date"))
    if data_date is None:
        raise ValueError("XER PROJECT table missing last_recalc_date (SR-1)")

    calendars: dict[str, WorkCalendar] = {}
    default_cal_id = ""
    for row in tables.get("CALENDAR", []):
        cid = row.fields.get("clndr_id", "")
        if not cid:
            continue
        is_def = row.fields.get("default_flag", "").upper() == "Y"
        hours = Decimal(row.fields.get("day_hr_cnt") or "8")
        cal = WorkCalendar(
            calendar_id=cid,
            name=row.fields.get("clndr_name") or cid,
            work_weekdays=frozenset({0, 1, 2, 3, 4}),
            hours_per_day=hours if hours > 0 else Decimal("8"),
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
    by_task_id: dict[str, str] = {}
    for row in tables.get("TASK", []):
        f = row.fields
        if proj_id and f.get("proj_id") and f.get("proj_id") != proj_id:
            continue
        tid = f.get("task_id", "")
        code = f.get("task_code") or tid
        cid = f.get("clndr_id") or default_cal_id
        cal = calendars.get(cid, calendars[default_cal_id])
        orig_hr = Decimal(f.get("target_drtn_hr_cnt") or "0")
        rem_hr = Decimal(f.get("remain_drtn_hr_cnt") or f.get("target_drtn_hr_cnt") or "0")
        act = Activity(
            activity_ref=code,
            uid=tid,
            code=code,
            name=f.get("task_name") or code,
            wbs_path=f.get("wbs_id") or "",
            activity_type=map_xer_activity_type(f.get("task_type")),
            calendar_id=cal.calendar_id,
            original_duration_wd=orig_hr / cal.hours_per_day,
            remaining_duration_wd=rem_hr / cal.hours_per_day,
            actual_start=_parse_date(f.get("act_start_date")),
            actual_finish=_parse_date(f.get("act_end_date")),
            constraint_type=map_xer_constraint(f.get("cstr_type")),
            constraint_date=_parse_date(f.get("cstr_date")),
            secondary_constraint_type=(
                map_xer_constraint(f.get("cstr_type2")) if f.get("cstr_type2") else None
            ),
            secondary_constraint_date=_parse_date(f.get("cstr_date2")),
            file_es=_parse_date(f.get("early_start_date")),
            file_ef=_parse_date(f.get("early_end_date")),
            file_ls=_parse_date(f.get("late_start_date")),
            file_lf=_parse_date(f.get("late_end_date")),
            file_total_float_wd=(
                Decimal(f["total_float_hr_cnt"]) / cal.hours_per_day
                if f.get("total_float_hr_cnt")
                else None
            ),
            baseline_start=_parse_date(f.get("target_start_date")),
            baseline_finish=_parse_date(f.get("target_end_date")),
            notes_text="",
            row=RowRef(
                table="TASK",
                row_key=tid,
                ordinal=row.ordinal,
                field_cols=row.field_cols,
            ),
        )
        activities[code] = act
        by_task_id[tid] = code

    lag_cal = map_xer_lag_calendar(chosen_proj.get("lag_hr_cnt_cal"))
    project_cal = calendars[default_cal_id]
    relationships: list[Relationship] = []
    for row in tables.get("TASKPRED", []):
        f = row.fields
        pred_code = by_task_id.get(f.get("pred_task_id", ""))
        succ_code = by_task_id.get(f.get("task_id", ""))
        if not pred_code or not succ_code:
            continue
        lag_hr = Decimal(f.get("lag_hr_cnt") or "0")
        pred_cal = calendars.get(activities[pred_code].calendar_id or default_cal_id, project_cal)
        succ_cal = calendars.get(activities[succ_code].calendar_id or default_cal_id, project_cal)
        lag_wd, is_pct = lag_to_working_days(
            lag_hr, "hours", lag_cal, pred_cal, succ_cal, project_cal
        )
        relationships.append(
            Relationship(
                pred_ref=pred_code,
                succ_ref=succ_code,
                type=map_xer_rel_type(f.get("pred_type")),
                lag_raw=lag_hr,
                lag_raw_unit="hours",
                lag_wd=lag_wd,
                lag_is_elapsed=(lag_cal == LagCalendar.twenty_four_hour),
                lag_is_percent=is_pct,
                row=RowRef(
                    table="TASKPRED",
                    row_key=f.get("task_pred_id") or str(row.ordinal),
                    ordinal=row.ordinal,
                    field_cols=row.field_cols,
                ),
            )
        )

    classify_mspdi_milestones(activities, relationships)
    finish_ref = _infer_finish_ref(activities, relationships)
    fmt: ScheduleFormat = "XER"
    return ScheduleModel(
        schedule_version_id=schedule_version_id or f"SV-{document_version_hash[:12]}",
        document_id=document_id,
        document_version_hash=document_version_hash,
        format=fmt,
        reader="csv",
        mpxj_version=None,
        project_short_name=chosen_proj.get("proj_short_name"),
        data_date=data_date,
        project_finish_ref=finish_ref,
        baseline_present=any(a.baseline_finish is not None for a in activities.values()),
        lag_calendar=lag_cal,
        progressed_mode=map_progressed_mode(chosen_proj.get("sched_progressed_act")),
        total_float_mode=map_total_float_mode(chosen_proj.get("float_type")),
        activities=activities,
        relationships=tuple(relationships),
        calendars=calendars,
        default_calendar_id=default_cal_id,
        parse_warnings=(),
        raw_row_counts={name: len(rows) for name, rows in tables.items()},
    )


def parse_mspdi_to_model(
    xml_text: str,
    *,
    document_id: str,
    document_version_hash: str,
    schedule_version_id: str | None = None,
) -> ScheduleModel:
    """Build a `ScheduleModel` from raw MSPDI XML without MPXJ."""
    tables = read_mspdi_raw_tables(xml_text)
    proj = tables["Project"][0].fields if tables["Project"] else {}
    data_date = _parse_date(proj.get("StatusDate") or proj.get("CurrentDate"))
    if data_date is None:
        raise ValueError("MSPDI Project missing StatusDate / CurrentDate (SR-1)")
    mins_per_day = Decimal(proj.get("MinutesPerDay") or "480")
    hours_per_day = mins_per_day / Decimal("60")

    calendars: dict[str, WorkCalendar] = {}
    default_cal_id = ""
    for row in tables["Calendar"]:
        cid = row.fields.get("UID", "")
        if not cid:
            continue
        is_def = row.fields.get("IsBaseCalendar") == "1"
        calendars[cid] = WorkCalendar(
            calendar_id=cid,
            name=row.fields.get("Name") or cid,
            work_weekdays=frozenset({0, 1, 2, 3, 4}),
            hours_per_day=hours_per_day if hours_per_day > 0 else Decimal("8"),
            exceptions={},
            is_default=is_def,
        )
        if is_def or not default_cal_id:
            default_cal_id = cid
    if not calendars:
        fallback = default_calendar()
        calendars[fallback.calendar_id] = fallback
        default_cal_id = fallback.calendar_id

    activities: dict[str, Activity] = {}
    for row in tables["Task"]:
        f = row.fields
        uid = f.get("UID", "")
        if not uid:
            continue
        code = f.get("ID") or uid
        cid = f.get("CalendarUID") or default_cal_id
        cal = calendars.get(cid, calendars[default_cal_id])
        orig_hr = _parse_iso_duration_hours(f.get("Duration"))
        rem_hr = _parse_iso_duration_hours(f.get("RemainingDuration") or f.get("Duration"))
        is_mile = f.get("Milestone") == "1"
        is_summary = f.get("Summary") == "1"
        atype = "wbs_summary" if is_summary else ("finish_milestone" if is_mile else "task")
        activities[uid] = Activity(
            activity_ref=uid,
            uid=uid,
            code=code,
            name=f.get("Name") or uid,
            wbs_path=f.get("WBS") or "",
            activity_type=atype,
            calendar_id=cal.calendar_id,
            original_duration_wd=orig_hr / cal.hours_per_day,
            remaining_duration_wd=rem_hr / cal.hours_per_day,
            actual_start=_parse_date(f.get("ActualStart")),
            actual_finish=_parse_date(f.get("ActualFinish")),
            constraint_type=map_mspdi_constraint(f.get("ConstraintType")),
            constraint_date=_parse_date(f.get("ConstraintDate")),
            secondary_constraint_type=None,
            secondary_constraint_date=None,
            file_es=_parse_date(f.get("EarlyStart")),
            file_ef=_parse_date(f.get("EarlyFinish")),
            file_ls=_parse_date(f.get("LateStart")),
            file_lf=_parse_date(f.get("LateFinish")),
            file_total_float_wd=None,
            baseline_start=None,
            baseline_finish=None,
            notes_text=f.get("Notes") or "",
            row=RowRef(
                table="Task",
                row_key=uid,
                ordinal=row.ordinal,
                field_cols=row.field_cols,
            ),
        )

    project_cal = calendars[default_cal_id]
    relationships: list[Relationship] = []
    for row in tables["PredecessorLink"]:
        f = row.fields
        pred_uid = f.get("PredecessorUID", "")
        succ_uid = f.get("SuccessorUID", "")
        if pred_uid not in activities or succ_uid not in activities:
            continue
        lag_raw = Decimal(f.get("LinkLag") or "0")
        lag_wd, is_pct = lag_to_working_days(
            lag_raw,
            "tenths_of_minute",
            LagCalendar.project_default,
            project_cal,
            project_cal,
            project_cal,
        )
        relationships.append(
            Relationship(
                pred_ref=pred_uid,
                succ_ref=succ_uid,
                type=map_mspdi_rel_type(f.get("Type")),
                lag_raw=lag_raw,
                lag_raw_unit="tenths_of_minute",
                lag_wd=lag_wd,
                lag_is_elapsed=False,
                lag_is_percent=is_pct,
                row=RowRef(
                    table="PredecessorLink",
                    row_key=f"{pred_uid}->{succ_uid}",
                    ordinal=row.ordinal,
                    field_cols=row.field_cols,
                ),
            )
        )

    classify_mspdi_milestones(activities, relationships)
    finish_ref = _infer_finish_ref(activities, relationships)
    return ScheduleModel(
        schedule_version_id=schedule_version_id or f"SV-{document_version_hash[:12]}",
        document_id=document_id,
        document_version_hash=document_version_hash,
        format="MSPDI",
        reader="csv",
        mpxj_version=None,
        project_short_name=proj.get("Name"),
        data_date=data_date,
        project_finish_ref=finish_ref,
        baseline_present=False,
        lag_calendar=LagCalendar.project_default,
        progressed_mode=ProgressedMode.retained_logic,
        total_float_mode=TotalFloatMode.finish,
        activities=activities,
        relationships=tuple(relationships),
        calendars=calendars,
        default_calendar_id=default_cal_id,
        parse_warnings=(),
        raw_row_counts={name: len(rows) for name, rows in tables.items()},
    )


def _infer_finish_ref(activities: dict[str, Activity], relationships: list[Relationship]) -> str:
    if not activities:
        return "FINISH"
    has_succ = {rel.pred_ref for rel in relationships}
    candidates = [ref for ref in activities if ref not in has_succ]
    if not candidates:
        candidates = sorted(activities)
    finishes = [ref for ref in candidates if activities[ref].activity_type == "finish_milestone"]
    if finishes:
        return sorted(finishes)[-1]
    return sorted(candidates)[-1]
