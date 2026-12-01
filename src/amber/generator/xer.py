"""Synthetic Primavera XER and MSPDI writers (DOC3-overall §3.11).

DOC4 A9 stub strategy: until Track B's MPXJ adapter exists, XER is written as raw tables
(`ERMHDR` header with a fixed export date, then `%T` table, `%F` fields, `%R` rows, `%E`),
tab-separated, CRLF line ends, cp1252 like a P6 export. MSPDI is a minimal Microsoft Project
XML document with the same tasks and links. Both are pure functions of the `Schedule`.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Iterable, Sequence
from datetime import date, datetime, time
from decimal import Decimal
from typing import Literal, Self

from pydantic import Field, model_validator

from amber.core.contract.base import StrictModel

__all__ = [
    "MSPDI_NS",
    "XER_EXPORT_DATE",
    "Calendar",
    "Predecessor",
    "Schedule",
    "ScheduleTask",
    "WbsNode",
    "write_mspdi",
    "write_xer",
]

XER_EXPORT_DATE = date(2000, 1, 1)
MSPDI_NS = "http://schemas.microsoft.com/project"
_RELATION_TO_MSPDI = {"FF": 0, "FS": 1, "SF": 2, "SS": 3}


class Calendar(StrictModel):
    calendar_id: int
    name: str
    work_days: tuple[int, ...] = (2, 3, 4, 5, 6)
    """P6 and MSPDI numbering: 1 = Sunday ... 7 = Saturday."""
    day_start: time = time(8)
    day_finish: time = time(16)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if not set(self.work_days) <= set(range(1, 8)):
            raise ValueError(f"calendar {self.calendar_id}: work_days must be within 1..7")
        if self.day_finish <= self.day_start:
            raise ValueError(f"calendar {self.calendar_id}: day_finish must follow day_start")
        return self

    @property
    def hours_per_day(self) -> Decimal:
        minutes = (self.day_finish.hour - self.day_start.hour) * 60 + (
            self.day_finish.minute - self.day_start.minute
        )
        return Decimal(minutes) / 60


class WbsNode(StrictModel):
    wbs_id: int
    code: str
    name: str
    parent_id: int | None = None
    """None marks the project node."""


class ScheduleTask(StrictModel):
    task_id: int
    code: str
    name: str
    wbs_id: int
    calendar_id: int
    duration_hours: Decimal = Field(ge=0)
    start: datetime
    finish: datetime
    task_type: Literal["TT_Task", "TT_Rsrc", "TT_StartMile", "TT_FinMile", "TT_LOE"] = "TT_Task"
    status: Literal["TK_NotStart", "TK_Active", "TK_Complete"] = "TK_NotStart"


class Predecessor(StrictModel):
    pred_id: int
    task_id: int
    predecessor_task_id: int
    relation: Literal["FS", "SS", "FF", "SF"] = "FS"
    lag_hours: Decimal = Decimal(0)


class Schedule(StrictModel):
    project_id: int
    project_code: str
    project_name: str
    planned_start: datetime
    data_date: datetime
    calendars: list[Calendar] = Field(min_length=1)
    """The first calendar is the project default."""
    wbs: list[WbsNode] = Field(min_length=1)
    tasks: list[ScheduleTask]
    predecessors: list[Predecessor] = Field(default_factory=list[Predecessor])

    @model_validator(mode="after")
    def _check_references(self) -> Self:
        _unique("calendar", (c.calendar_id for c in self.calendars))
        _unique("wbs", (w.wbs_id for w in self.wbs))
        _unique("task", (t.task_id for t in self.tasks))
        _unique("predecessor", (p.pred_id for p in self.predecessors))
        calendars = {c.calendar_id for c in self.calendars}
        wbs = {w.wbs_id for w in self.wbs}
        tasks = {t.task_id for t in self.tasks}
        for w in self.wbs:
            _known("wbs parent", w.parent_id, wbs)
        for t in self.tasks:
            _known("wbs", t.wbs_id, wbs)
            _known("calendar", t.calendar_id, calendars)
            if t.finish < t.start:
                raise ValueError(f"task {t.task_id}: finish precedes start")
        for p in self.predecessors:
            _known("task", p.task_id, tasks)
            _known("predecessor task", p.predecessor_task_id, tasks)
        return self


def _unique(kind: str, ids: Iterable[int]) -> None:
    dupes = sorted(i for i, n in Counter(ids).items() if n > 1)
    if dupes:
        raise ValueError(f"duplicate {kind} ids: {dupes}")


def _known(kind: str, ref: int | None, ids: set[int]) -> None:
    if ref is not None and ref not in ids:
        raise ValueError(f"unknown {kind} id {ref}")


# XER


def _num(value: Decimal) -> str:
    return format(value.normalize(), "f")


def _dt(value: datetime) -> str:
    return value.strftime("%Y-%m-%d %H:%M")


def _clndr_data(cal: Calendar) -> str:
    start, finish = cal.day_start.strftime("%H:%M"), cal.day_finish.strftime("%H:%M")
    days = "".join(
        f"(0||{d}()((0||0(s|{start}|f|{finish})())))" if d in cal.work_days else f"(0||{d}()())"
        for d in range(1, 8)
    )
    return f"(0||CalendarData()((0||DaysOfWeek()({days}))))"


def _tables(s: Schedule) -> list[tuple[str, list[str], list[list[str]]]]:
    default_cal = s.calendars[0].calendar_id
    return [
        (
            "CALENDAR",
            ["clndr_id", "default_flag", "clndr_name", "clndr_type", "day_hr_cnt", "clndr_data"],
            [
                [
                    str(c.calendar_id),
                    "Y" if c.calendar_id == default_cal else "N",
                    c.name,
                    "CA_Base",
                    _num(c.hours_per_day),
                    _clndr_data(c),
                ]
                for c in s.calendars
            ],
        ),
        (
            "PROJECT",
            ["proj_id", "proj_short_name", "clndr_id", "plan_start_date", "last_recalc_date"],
            [
                [
                    str(s.project_id),
                    s.project_code,
                    str(default_cal),
                    _dt(s.planned_start),
                    _dt(s.data_date),
                ]
            ],
        ),
        (
            "PROJWBS",
            [
                "wbs_id",
                "proj_id",
                "seq_num",
                "proj_node_flag",
                "status_code",
                "wbs_short_name",
                "wbs_name",
                "parent_wbs_id",
            ],
            [
                [
                    str(w.wbs_id),
                    str(s.project_id),
                    str(i),
                    "Y" if w.parent_id is None else "N",
                    "WS_Open",
                    w.code,
                    w.name,
                    "" if w.parent_id is None else str(w.parent_id),
                ]
                for i, w in enumerate(s.wbs)
            ],
        ),
        (
            "TASK",
            [
                "task_id",
                "proj_id",
                "wbs_id",
                "clndr_id",
                "task_type",
                "status_code",
                "task_code",
                "task_name",
                "duration_type",
                "target_drtn_hr_cnt",
                "remain_drtn_hr_cnt",
                "target_start_date",
                "target_end_date",
            ],
            [
                [
                    str(t.task_id),
                    str(s.project_id),
                    str(t.wbs_id),
                    str(t.calendar_id),
                    t.task_type,
                    t.status,
                    t.code,
                    t.name,
                    "DT_FixedDUR2",
                    _num(t.duration_hours),
                    "0" if t.status == "TK_Complete" else _num(t.duration_hours),
                    _dt(t.start),
                    _dt(t.finish),
                ]
                for t in s.tasks
            ],
        ),
        (
            "TASKPRED",
            [
                "task_pred_id",
                "task_id",
                "pred_task_id",
                "proj_id",
                "pred_proj_id",
                "pred_type",
                "lag_hr_cnt",
            ],
            [
                [
                    str(p.pred_id),
                    str(p.task_id),
                    str(p.predecessor_task_id),
                    str(s.project_id),
                    str(s.project_id),
                    f"PR_{p.relation}",
                    _num(p.lag_hours),
                ]
                for p in s.predecessors
            ],
        ),
    ]


def _line(tag: str, cells: Sequence[str]) -> str:
    for cell in cells:
        if any(ch in cell for ch in "\t\r\n"):
            raise ValueError(f"XER cell {cell!r} contains a tab or newline")
    return "\t".join([tag, *cells])


def write_xer(schedule: Schedule) -> bytes:
    """Raw-table XER: `ERMHDR`, then CALENDAR, PROJECT, PROJWBS, TASK, TASKPRED, then `%E`."""
    header = [
        "19.12",
        XER_EXPORT_DATE.isoformat(),
        "Project",
        "amber-generator",
        "amber-generator",
        "dbxDatabaseNoName",
        "Project Management",
        "USD",
    ]
    lines = [_line("ERMHDR", header)]
    for name, fields, rows in _tables(schedule):
        lines.append(_line("%T", [name]))
        lines.append(_line("%F", fields))
        lines.extend(_line("%R", row) for row in rows)
    lines.append("%E")
    return ("\r\n".join(lines) + "\r\n").encode("cp1252")


# MSPDI


def _iso(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%S")


def _duration(hours: Decimal) -> str:
    minutes = int((hours * 60).to_integral_value())
    return f"PT{minutes // 60}H{minutes % 60}M0S"


def _sub(parent: ET.Element, tag: str, text: str | None = None) -> ET.Element:
    el = ET.SubElement(parent, f"{{{MSPDI_NS}}}{tag}")
    if text is not None:
        el.text = text
    return el


def write_mspdi(schedule: Schedule) -> bytes:
    """Minimal MSPDI XML: project header, calendars with working days, tasks with links."""
    root = ET.Element(f"{{{MSPDI_NS}}}Project")
    _sub(root, "SaveVersion", "14")
    _sub(root, "Name", schedule.project_name)
    _sub(root, "StartDate", _iso(schedule.planned_start))
    _sub(root, "CalendarUID", str(schedule.calendars[0].calendar_id))
    calendars = _sub(root, "Calendars")
    for cal in schedule.calendars:
        el = _sub(calendars, "Calendar")
        _sub(el, "UID", str(cal.calendar_id))
        _sub(el, "Name", cal.name)
        _sub(el, "IsBaseCalendar", "1")
        week = _sub(el, "WeekDays")
        for d in range(1, 8):
            day = _sub(week, "WeekDay")
            _sub(day, "DayType", str(d))
            _sub(day, "DayWorking", "1" if d in cal.work_days else "0")
            if d in cal.work_days:
                span = _sub(_sub(day, "WorkingTimes"), "WorkingTime")
                _sub(span, "FromTime", cal.day_start.strftime("%H:%M:%S"))
                _sub(span, "ToTime", cal.day_finish.strftime("%H:%M:%S"))
    wbs_codes = {w.wbs_id: w.code for w in schedule.wbs}
    links: dict[int, list[Predecessor]] = {}
    for p in schedule.predecessors:
        links.setdefault(p.task_id, []).append(p)
    tasks = _sub(root, "Tasks")
    for i, t in enumerate(schedule.tasks, start=1):
        el = _sub(tasks, "Task")
        _sub(el, "UID", str(t.task_id))
        _sub(el, "ID", str(i))
        _sub(el, "Name", t.name)
        _sub(el, "WBS", wbs_codes[t.wbs_id])
        _sub(el, "OutlineLevel", "1")
        _sub(el, "Start", _iso(t.start))
        _sub(el, "Finish", _iso(t.finish))
        _sub(el, "Duration", _duration(t.duration_hours))
        _sub(el, "Milestone", "1" if t.task_type in ("TT_StartMile", "TT_FinMile") else "0")
        _sub(el, "CalendarUID", str(t.calendar_id))
        for p in links.get(t.task_id, []):
            link = _sub(el, "PredecessorLink")
            _sub(link, "PredecessorUID", str(p.predecessor_task_id))
            _sub(link, "Type", str(_RELATION_TO_MSPDI[p.relation]))
            _sub(link, "LinkLag", str(int((p.lag_hours * 600).to_integral_value())))
            _sub(link, "LagFormat", "5")
    ET.register_namespace("", MSPDI_NS)
    return ET.tostring(root, encoding="UTF-8", xml_declaration=True)
