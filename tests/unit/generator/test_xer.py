from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from amber.generator.xer import (
    Calendar,
    Predecessor,
    Schedule,
    ScheduleTask,
    WbsNode,
    write_mspdi,
    write_xer,
)

NS = {"p": "http://schemas.microsoft.com/project"}


def _schedule() -> Schedule:
    start = datetime(2026, 3, 2, 8)
    return Schedule(
        project_id=100,
        project_code="SYN-P100",
        project_name="SYN-Data Hall Fit-out",
        planned_start=start,
        data_date=start,
        calendars=[Calendar(calendar_id=1, name="SYN-5x8")],
        wbs=[
            WbsNode(wbs_id=10, code="SYN-P100", name="Project"),
            WbsNode(wbs_id=11, code="ELEC", name="Electrical", parent_id=10),
        ],
        tasks=[
            ScheduleTask(
                task_id=1000,
                code="A1000",
                name="Approve switchboard submittal",
                wbs_id=11,
                calendar_id=1,
                duration_hours=Decimal(40),
                start=start,
                finish=datetime(2026, 3, 6, 17),
            ),
            ScheduleTask(
                task_id=1010,
                code="A1010",
                name="Switchboard delivered",
                wbs_id=11,
                calendar_id=1,
                duration_hours=Decimal(0),
                start=datetime(2026, 5, 4, 8),
                finish=datetime(2026, 5, 4, 8),
                task_type="TT_FinMile",
            ),
        ],
        predecessors=[
            Predecessor(pred_id=1, task_id=1010, predecessor_task_id=1000, lag_hours=Decimal(8))
        ],
    )


def _parse_xer(data: bytes) -> tuple[list[str], dict[str, list[dict[str, str]]]]:
    """A deliberately tiny XER reader: %T table, %F fields, %R rows, %E end."""
    lines = data.decode("cp1252").split("\r\n")
    header = lines[0].split("\t")
    tables: dict[str, list[dict[str, str]]] = {}
    table = ""
    fields: list[str] = []
    assert lines[-2] == "%E"
    assert lines[-1] == ""
    for line in lines[1:-2]:
        tag, *cells = line.split("\t")
        if tag == "%T":
            table = cells[0]
            tables[table] = []
        elif tag == "%F":
            fields = cells
        else:
            assert tag == "%R"
            assert len(cells) == len(fields)
            tables[table].append(dict(zip(fields, cells, strict=True)))
    return header, tables


def test_xer_round_trips_through_a_local_parser() -> None:
    header, tables = _parse_xer(write_xer(_schedule()))
    assert header[0] == "ERMHDR"
    assert header[2] == "2000-01-01"
    assert list(tables) == ["CALENDAR", "PROJECT", "PROJWBS", "TASK", "TASKPRED"]
    [project] = tables["PROJECT"]
    assert project["proj_short_name"] == "SYN-P100"
    assert project["plan_start_date"] == "2026-03-02 08:00"
    assert [w["parent_wbs_id"] for w in tables["PROJWBS"]] == ["", "10"]
    tasks = {t["task_code"]: t for t in tables["TASK"]}
    assert tasks["A1010"]["task_type"] == "TT_FinMile"
    assert tasks["A1000"]["target_drtn_hr_cnt"] == "40"
    [pred] = tables["TASKPRED"]
    assert (pred["task_id"], pred["pred_task_id"], pred["pred_type"]) == ("1010", "1000", "PR_FS")
    assert pred["lag_hr_cnt"] == "8"


def test_xer_and_mspdi_are_byte_stable() -> None:
    assert write_xer(_schedule()) == write_xer(_schedule())
    assert write_mspdi(_schedule()) == write_mspdi(_schedule())


def test_mspdi_round_trips() -> None:
    root = ET.fromstring(write_mspdi(_schedule()))
    assert root.findtext("p:Name", namespaces=NS) == "SYN-Data Hall Fit-out"
    tasks = root.findall("p:Tasks/p:Task", NS)
    assert [t.findtext("p:Name", namespaces=NS) for t in tasks] == [
        "Approve switchboard submittal",
        "Switchboard delivered",
    ]
    assert tasks[0].findtext("p:Duration", namespaces=NS) == "PT40H0M0S"
    assert tasks[1].findtext("p:Milestone", namespaces=NS) == "1"
    link = tasks[1].find("p:PredecessorLink", NS)
    assert link is not None
    assert link.findtext("p:PredecessorUID", namespaces=NS) == "1000"
    assert link.findtext("p:Type", namespaces=NS) == "1"
    assert link.findtext("p:LinkLag", namespaces=NS) == "4800"


def test_schedule_rejects_dangling_references() -> None:
    data = _schedule().model_dump()
    data["predecessors"][0]["predecessor_task_id"] = 9999
    with pytest.raises(ValidationError, match="9999"):
        Schedule.model_validate(data)


def test_xer_rejects_tab_in_a_cell() -> None:
    data = _schedule().model_dump()
    data["tasks"][0]["name"] = "bad\tname"
    with pytest.raises(ValueError, match="tab"):
        write_xer(Schedule.model_validate(data))
