"""Step 5 tests: raw tables, CSV bundle, field maps, and JVM/MPXJ reader."""

from __future__ import annotations

import ast
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from amber.core.contract.tasks.schedule_risk import ConstraintType, LagCalendar
from amber.specialists.schedule_risk.adapters.csv_bundle import read_csv_bundle
from amber.specialists.schedule_risk.adapters.field_maps import (
    map_mspdi_constraint,
    map_xer_activity_type,
    map_xer_constraint,
)
from amber.specialists.schedule_risk.adapters.mpxj_reader import (
    check_reader_agreement,
    read_schedule_mpxj,
)
from amber.specialists.schedule_risk.adapters.raw_tables import (
    parse_mspdi_to_model,
    read_mspdi_raw_tables,
    read_xer_raw_tables,
)
from amber.specialists.schedule_risk.adapters.registry import (
    ScheduleReaderRegistry,
    sniff_schedule_format,
)

ROOT = Path(__file__).resolve().parents[3]

MINIMAL_XER = (
    "ERMHDR\t20.12\t2026-11-16\tProject\tadmin\tadmin\tdbxDatabaseNoName\tProject Management\tUSD\n"
    "%T\tPROJECT\n"
    "%F\tproj_id\tproj_short_name\tlast_recalc_date\n"
    "%R\t1\tSYN-DC1\t2026-11-16 08:00\n"
    "%T\tPROJWBS\n"
    "%F\twbs_id\tproj_id\tparent_wbs_id\twbs_short_name\twbs_name\tproj_node_flag\n"
    "%R\t10\t1\t\tSYN-DC1\tSYN-DC1\tY\n"
    "%T\tCALENDAR\n"
    "%F\tclndr_id\tclndr_name\tdefault_flag\tday_hr_cnt\n"
    "%R\t10\tStandard 5-Day\tY\t8\n"
    "%T\tTASK\n"
    "%F\ttask_id\tproj_id\twbs_id\ttask_code\ttask_name\ttask_type\tclndr_id\ttarget_drtn_hr_cnt\tremain_drtn_hr_cnt\tcstr_type\tcstr_date\n"
    "%R\t100\t1\t10\tA-100\tCivil Start\tTT_Mile\t10\t0\t0\tCS_MANDSTART\t2026-11-16\n"
    "%R\t101\t1\t10\tA-4110\tDeliver Generator\tTT_Task\t10\t80\t80\tCS_MSOA\t2026-12-01\n"
    "%R\t102\t1\t10\tA-4120\tSet Generator\tTT_FinMile\t10\t0\t0\t\t\n"
    "%T\tTASKPRED\n"
    "%F\ttask_pred_id\ttask_id\tpred_task_id\tproj_id\tpred_proj_id\tpred_type\tlag_hr_cnt\n"
    "%R\t1\t101\t100\t1\t1\tPR_FS\t0\n"
    "%R\t2\t102\t101\t1\t1\tPR_FS\t16\n"
    "%E\n"
)

MINIMAL_MSPDI = """<?xml version="1.0" encoding="UTF-8"?>
<Project xmlns="http://schemas.microsoft.com/project">
  <Name>SYN-DC1</Name>
  <StatusDate>2026-11-16T08:00:00</StatusDate>
  <MinutesPerDay>480</MinutesPerDay>
  <Calendars>
    <Calendar>
      <UID>1</UID>
      <Name>Standard</Name>
      <IsBaseCalendar>1</IsBaseCalendar>
      <WeekDays>
        <WeekDay><DayType>1</DayType><DayWorking>0</DayWorking></WeekDay>
        <WeekDay><DayType>2</DayType><DayWorking>1</DayWorking></WeekDay>
        <WeekDay><DayType>3</DayType><DayWorking>1</DayWorking></WeekDay>
        <WeekDay><DayType>4</DayType><DayWorking>1</DayWorking></WeekDay>
        <WeekDay><DayType>5</DayType><DayWorking>1</DayWorking></WeekDay>
        <WeekDay><DayType>6</DayType><DayWorking>1</DayWorking></WeekDay>
        <WeekDay><DayType>7</DayType><DayWorking>0</DayWorking></WeekDay>
      </WeekDays>
    </Calendar>
  </Calendars>
  <Tasks>
    <Task>
      <UID>0</UID><ID>0</ID><Name>Project Summary</Name><Summary>1</Summary><Milestone>0</Milestone>
    </Task>
    <Task>
      <UID>1</UID><ID>1</ID><Name>Deliver Generator</Name>
      <Duration>PT80H0M0S</Duration><RemainingDuration>PT80H0M0S</RemainingDuration>
      <Milestone>0</Milestone><Summary>0</Summary><CalendarUID>1</CalendarUID>
      <ConstraintType>4</ConstraintType><ConstraintDate>2026-12-01T08:00:00</ConstraintDate>
    </Task>
    <Task>
      <UID>2</UID><ID>2</ID><Name>Set Generator</Name>
      <Duration>PT0H0M0S</Duration><RemainingDuration>PT0H0M0S</RemainingDuration>
      <Milestone>1</Milestone><Summary>0</Summary><CalendarUID>1</CalendarUID>
      <PredecessorLink>
        <PredecessorUID>1</PredecessorUID><Type>1</Type><LinkLag>9600</LinkLag>
      </PredecessorLink>
    </Task>
  </Tasks>
</Project>
"""


def test_raw_tables_independent_of_mpxj() -> None:
    raw_path = (
        ROOT / "src" / "amber" / "specialists" / "schedule_risk" / "adapters" / "raw_tables.py"
    )
    tree = ast.parse(raw_path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith(("mpxj", "jpype"))
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith(("mpxj", "jpype"))

    adapters_dir = ROOT / "src" / "amber" / "specialists" / "schedule_risk" / "adapters"
    for py_file in adapters_dir.glob("*.py"):
        if py_file.name == "jvm.py":
            continue
        parsed = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(parsed):
            if isinstance(node, ast.Import):
                assert all(not a.name.startswith("jpype") for a in node.names), py_file.name
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith("jpype"), py_file.name

    xer_tables = read_xer_raw_tables(MINIMAL_XER)
    assert len(xer_tables["TASK"]) == 3
    assert len(xer_tables["TASKPRED"]) == 2

    mspdi_tables = read_mspdi_raw_tables(MINIMAL_MSPDI)
    assert len(mspdi_tables["Task"]) >= 2
    assert len(mspdi_tables["PredecessorLink"]) == 1


def test_csv_bundle(tmp_path: Path) -> None:
    (tmp_path / "project.csv").write_text(
        "project_short_name,data_date,project_finish_ref,lag_calendar,progressed_mode,total_float_mode\n"
        "SYN-CSV,2026-11-16,A-20,project_default,retained_logic,finish\n",
        encoding="utf-8",
    )
    (tmp_path / "calendars.csv").write_text(
        "calendar_id,name,work_weekdays,hours_per_day,is_default\n"
        "CAL-1,Standard,0|1|2|3|4,8,true\n",
        encoding="utf-8",
    )
    (tmp_path / "activities.csv").write_text(
        "activity_ref,uid,code,name,wbs_path,activity_type,calendar_id,original_duration_wd,remaining_duration_wd,constraint_type,constraint_date\n"
        "A-10,10,A-10,Deliver Generator,1.1,task,CAL-1,10,10,AS_SOON_AS_POSSIBLE,\n"
        "A-20,20,A-20,Set Generator,1.2,finish_milestone,CAL-1,0,0,AS_SOON_AS_POSSIBLE,\n",
        encoding="utf-8",
    )
    (tmp_path / "relationships.csv").write_text(
        "pred_ref,succ_ref,type,lag_raw,lag_raw_unit\nA-10,A-20,FS,2,wd\n",
        encoding="utf-8",
    )
    model = read_csv_bundle(tmp_path, document_id="DOC-CSV", document_version_hash="h-csv")
    assert model.data_date == date(2026, 11, 16)
    assert model.lag_calendar == LagCalendar.project_default
    assert len(model.activities) == 2
    assert model.relationships[0].lag_wd == Decimal("2")
    assert model.reader_agreement is True


def test_reader_agreement_flag(tmp_path: Path) -> None:
    assert check_reader_agreement({"TASK": 3, "TASKPRED": 2}, activity_count=3, rel_count=2) is True
    assert (
        check_reader_agreement({"TASK": 3, "TASKPRED": 2}, activity_count=2, rel_count=2) is False
    )
    assert (
        check_reader_agreement({"Task": 3, "PredecessorLink": 1}, activity_count=3, rel_count=0)
        is False
    )

    xer_file = tmp_path / "sample.xer"
    xer_file.write_text(MINIMAL_XER, encoding="utf-8")
    assert sniff_schedule_format(xer_file) == "XER"
    registry = ScheduleReaderRegistry()
    # Force fallback raw-table reader path
    model = registry.read(
        xer_file,
        document_id="DOC-XER",
        document_version_hash="h-xer",
        prefer_mpxj=False,
    )
    assert len(model.activities) == 3
    assert model.activities["A-4110"].constraint_type == ConstraintType.START_NO_EARLIER_THAN


@pytest.mark.jvm
def test_xer_field_map(tmp_path: Path) -> None:
    assert map_xer_constraint("CS_SNET") == ConstraintType.START_NO_EARLIER_THAN
    assert map_xer_constraint("CS_MANDFIN") == ConstraintType.MUST_FINISH_ON
    xer_file = tmp_path / "sample.xer"
    xer_file.write_text(MINIMAL_XER, encoding="utf-8")
    model = read_schedule_mpxj(
        xer_file,
        document_id="DOC-XER",
        document_version_hash="h-xer",
        fmt="XER",
    )
    assert model.reader == "mpxj"
    assert model.mpxj_version is not None
    assert len(model.activities) == 3
    assert model.reader_agreement is True
    assert model.activities["A-4110"].constraint_type == ConstraintType.START_NO_EARLIER_THAN


@pytest.mark.jvm
def test_mspdi_field_map(tmp_path: Path) -> None:
    assert map_mspdi_constraint(4) == ConstraintType.START_NO_EARLIER_THAN
    assert map_mspdi_constraint(2) == ConstraintType.MUST_START_ON
    xml_file = tmp_path / "sample.xml"
    xml_file.write_text(MINIMAL_MSPDI, encoding="utf-8")
    model = read_schedule_mpxj(
        xml_file,
        document_id="DOC-XML",
        document_version_hash="h-xml",
        fmt="MSPDI",
    )
    assert model.reader == "mpxj"
    assert len(model.activities) >= 2
    assert len(model.relationships) == 1


def test_start_and_finish_milestone_classification(tmp_path: Path) -> None:
    from datetime import datetime

    from amber.generator.families.schedule_risk.mutators import (
        build_dc_schedule,
        serialize_schedule,
    )

    assert map_xer_activity_type("TT_StartMile") == "start_milestone"
    assert map_xer_activity_type("TT_Mile") == "start_milestone"
    assert map_xer_activity_type("TT_FinMile") == "finish_milestone"

    mspdi_with_start = (
        MINIMAL_MSPDI.replace(
            "<Tasks>",
            "<StatusDate>2026-11-18T08:00:00</StatusDate>\n  <Tasks>",
        )
        .replace(
            "<UID>1</UID><ID>1</ID><Name>Deliver Generator</Name>",
            "<UID>1</UID><ID>1</ID><Name>Start</Name>\n      "
            "<Duration>PT0H0M0S</Duration><RemainingDuration>PT0H0M0S</RemainingDuration>\n      "
            "<Milestone>1</Milestone><Summary>0</Summary><CalendarUID>1</CalendarUID>\n"
            "    </Task>\n    <Task>\n      "
            "<UID>3</UID><ID>3</ID><Name>Deliver Generator</Name>\n      "
            "<PredecessorLink><PredecessorUID>1</PredecessorUID><Type>1</Type></PredecessorLink>",
        )
        .replace(
            "<PredecessorUID>1</PredecessorUID><Type>1</Type><LinkLag>9600",
            "<PredecessorUID>3</PredecessorUID><Type>1</Type><LinkLag>9600",
        )
    )
    xml_path = tmp_path / "start_and_fin.xml"
    xml_path.write_text(mspdi_with_start, encoding="utf-8")

    raw_model = parse_mspdi_to_model(
        mspdi_with_start, document_id="DOC-MS", document_version_hash="h-ms"
    )
    assert raw_model.activities["1"].activity_type == "start_milestone"
    assert raw_model.activities["2"].activity_type == "finish_milestone"

    mpxj_model = read_schedule_mpxj(
        xml_path, document_id="DOC-MS", document_version_hash="h-ms", fmt="MSPDI"
    )
    assert mpxj_model.activities["1"].activity_type == "start_milestone"
    assert mpxj_model.activities["2"].activity_type == "finish_milestone"

    sched = build_dc_schedule(
        project_id=99,
        project_code="MS-99",
        project_name="Milestone Test",
        data_date=datetime(2026, 11, 18, 8, 0),
    )
    for fmt, start_ref, fin_ref in (("MSPDI", "100", "105"), ("XER", "START", "FINISH")):
        fname, _, raw_bytes = serialize_schedule(sched, fmt)
        fpath = tmp_path / f"{fmt}_{fname}"
        fpath.write_bytes(raw_bytes)
        loaded = ScheduleReaderRegistry().read(
            fpath, document_id=f"DOC-{fmt}", document_version_hash=f"h-{fmt}"
        )
        assert loaded.activities[start_ref].activity_type == "start_milestone"
        assert loaded.activities[fin_ref].activity_type == "finish_milestone"
