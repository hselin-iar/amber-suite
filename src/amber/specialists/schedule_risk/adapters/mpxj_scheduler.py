"""MPXJ CPM cross-check with file_dates fallback for non-default P6 options (E-6, §P.13 row 13)."""
# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false, reportUnknownArgumentType=false, reportUnknownVariableType=false

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal

from amber.core.contract.tasks.schedule_risk import LagCalendar, ProgressedMode, TotalFloatMode
from amber.specialists.schedule_risk.adapters.jvm import ensure_jvm, jvm_available
from amber.specialists.schedule_risk.ids import computation_id
from amber.specialists.schedule_risk.models import CpmResult, ScheduleModel

__all__ = [
    "CrossCheckReference",
    "SchedulerFn",
    "build_file_dates_reference",
    "cross_check_schedule",
    "has_default_p6_options",
]

ReferenceKind = Literal["mpxj_primavera", "mpxj_microsoft", "file_dates"]
SchedulerFn = Callable[[Path, ScheduleModel], CpmResult | None]


class CrossCheckReference:
    """Result of obtaining the independent CPM reference for SR-11 cross-check."""

    def __init__(self, reference: ReferenceKind, cpm: CpmResult | None) -> None:
        self.reference = reference
        self.cpm = cpm


def has_default_p6_options(model: ScheduleModel) -> bool:
    """Return True when XER/schedule options match standard Primavera retained-logic defaults."""
    return (
        model.lag_calendar in (LagCalendar.successor, LagCalendar.project_default)
        and model.progressed_mode == ProgressedMode.retained_logic
        and model.total_float_mode == TotalFloatMode.finish
    )


def _to_date(val: Any) -> date | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    text = str(val).strip()
    if len(text) >= 10 and text[4:5] == "-" and text[7:8] == "-":
        try:
            return date.fromisoformat(text[:10])
        except ValueError:
            return None
    if hasattr(val, "toLocalDate"):
        try:
            ld = val.toLocalDate()
            return date(int(ld.getYear()), int(ld.getMonthValue()), int(ld.getDayOfMonth()))
        except Exception:
            return None
    return None


def build_file_dates_reference(model: ScheduleModel) -> CpmResult | None:
    """Build a reference CpmResult from parsed activity file ES/EF/LS/LF/TotalFloat fields."""
    es: dict[str, date] = {}
    ef: dict[str, date] = {}
    ls: dict[str, date] = {}
    lf: dict[str, date] = {}
    tf: dict[str, int] = {}
    for ref, act in model.activities.items():
        if act.file_es is not None:
            es[ref] = act.file_es
        if act.file_ef is not None:
            ef[ref] = act.file_ef
        if act.file_ls is not None:
            ls[ref] = act.file_ls
        if act.file_lf is not None:
            lf[ref] = act.file_lf
        if act.file_total_float_wd is not None:
            tf[ref] = round(act.file_total_float_wd)
    if not ef and not es:
        return None
    fin_ref = model.project_finish_ref
    fin_date = ef.get(fin_ref) or lf.get(fin_ref) or max(ef.values(), default=model.data_date)
    engine: Literal["ours", "mpxj_primavera", "mpxj_microsoft"] = (
        "mpxj_primavera" if model.format in ("XER", "PMXML") else "mpxj_microsoft"
    )
    comp_id = computation_id("REF", model.schedule_version_id, "file_dates", fin_date.isoformat())
    return CpmResult(
        computation_id=comp_id,
        engine=engine,
        es=es,
        ef=ef,
        ls=ls,
        lf=lf,
        total_float_wd=tf,
        finish_date=fin_date,
        finish_ref=fin_ref,
        driving_paths={},
        options={"reference": "file_dates"},
        overrides=(),
    )


def _run_mpxj_scheduler(file_path: Path, model: ScheduleModel) -> CpmResult | None:
    if not jvm_available():
        return None
    ensure_jvm()
    from org.mpxj.reader import UniversalProjectReader  # type: ignore[import-not-found]

    project = UniversalProjectReader().read(str(file_path))
    if project is None:
        return None

    scheduler_cls: Any = None
    engine: Literal["mpxj_primavera", "mpxj_microsoft"]
    if model.format in ("XER", "PMXML"):
        engine = "mpxj_primavera"
        try:
            from org.mpxj.primavera import PrimaveraScheduler  # type: ignore[import-not-found]

            scheduler_cls = PrimaveraScheduler
        except Exception:
            scheduler_cls = None
    else:
        engine = "mpxj_microsoft"
        try:
            from org.mpxj.microsoft import MicrosoftScheduler  # type: ignore[import-not-found]

            scheduler_cls = MicrosoftScheduler
        except Exception:
            scheduler_cls = None

    if scheduler_cls is None:
        return None

    scheduler = scheduler_cls()
    start_dt = (
        project.getProjectProperties().getStatusDate()
        or project.getProjectProperties().getStartDate()
    )
    try:
        scheduler.schedule(project, start_dt)
    except TypeError:
        scheduler.schedule(project)

    hours_per_day = float((project.getProjectProperties().getMinutesPerDay() or 480) / 60.0)
    es: dict[str, date] = {}
    ef: dict[str, date] = {}
    ls: dict[str, date] = {}
    lf: dict[str, date] = {}
    tf: dict[str, int] = {}

    for task in project.getTasks():
        uid = task.getUniqueID()
        if uid is None or int(uid) == 0:
            continue
        code = str(task.getActivityID() or f"UID-{uid}")
        ref = code if code in model.activities else f"UID-{uid}"
        if ref not in model.activities:
            continue
        d_es = _to_date(task.getEarlyStart() or task.getStart())
        d_ef = _to_date(task.getEarlyFinish() or task.getFinish())
        d_ls = _to_date(task.getLateStart())
        d_lf = _to_date(task.getLateFinish())
        if d_es is not None:
            es[ref] = d_es
        if d_ef is not None:
            ef[ref] = d_ef
        if d_ls is not None:
            ls[ref] = d_ls
        if d_lf is not None:
            lf[ref] = d_lf
        j_tf = task.getTotalSlack()
        if j_tf is not None:
            raw_v = float(j_tf.getDuration())
            units = str(j_tf.getUnits()).upper()
            if "HOUR" in units and hours_per_day > 0:
                tf[ref] = round(raw_v / hours_per_day)
            else:
                tf[ref] = round(raw_v)

    fin_ref = model.project_finish_ref
    fin_date = ef.get(fin_ref) or max(ef.values(), default=model.data_date)
    comp_id = computation_id("REF", model.schedule_version_id, engine, fin_date.isoformat())
    return CpmResult(
        computation_id=comp_id,
        engine=engine,
        es=es,
        ef=ef,
        ls=ls,
        lf=lf,
        total_float_wd=tf,
        finish_date=fin_date,
        finish_ref=fin_ref,
        driving_paths={},
        options={"reference": engine},
        overrides=(),
    )


def cross_check_schedule(
    model: ScheduleModel,
    *,
    source_path: Path | None = None,
    scheduler_fn: SchedulerFn | None = None,
) -> CrossCheckReference:
    """Choose MPXJ scheduler or file_dates reference (E-6 falls back on non-default options)."""
    default_opts = has_default_p6_options(model)
    if default_opts and model.format != "CSV" and source_path is not None:
        runner = scheduler_fn or _run_mpxj_scheduler
        try:
            res = runner(source_path, model)
        except Exception:
            res = None
        if res is not None:
            ref: ReferenceKind = (
                "mpxj_primavera" if model.format in ("XER", "PMXML") else "mpxj_microsoft"
            )
            return CrossCheckReference(reference=ref, cpm=res)

    return CrossCheckReference(
        reference="file_dates",
        cpm=build_file_dates_reference(model),
    )
