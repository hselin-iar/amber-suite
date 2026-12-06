"""Field and enum mappings for Primavera XER, MSPDI XML, and CSV (DOC3 §P.13 row 5)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import Literal

from amber.core.contract.tasks.schedule_risk import (
    ConstraintType,
    LagCalendar,
    ProgressedMode,
    TotalFloatMode,
)
from amber.specialists.schedule_risk.models import Activity, Relationship

__all__ = [
    "classify_mspdi_milestones",
    "map_mspdi_constraint",
    "map_mspdi_rel_type",
    "map_progressed_mode",
    "map_total_float_mode",
    "map_xer_activity_type",
    "map_xer_constraint",
    "map_xer_lag_calendar",
    "map_xer_rel_type",
]

_XER_CONSTRAINTS: dict[str, ConstraintType] = {
    "": ConstraintType.AS_SOON_AS_POSSIBLE,
    "CS_ASAP": ConstraintType.AS_SOON_AS_POSSIBLE,
    "CS_ALAP": ConstraintType.AS_LATE_AS_POSSIBLE,
    "CS_MSO": ConstraintType.START_ON,
    "CS_MEO": ConstraintType.FINISH_ON,
    "CS_MSOA": ConstraintType.START_NO_EARLIER_THAN,
    "CS_MSOB": ConstraintType.START_NO_LATER_THAN,
    "CS_SNET": ConstraintType.START_NO_EARLIER_THAN,
    "CS_SNLT": ConstraintType.START_NO_LATER_THAN,
    "CS_MEOA": ConstraintType.FINISH_NO_EARLIER_THAN,
    "CS_MEOB": ConstraintType.FINISH_NO_LATER_THAN,
    "CS_FNET": ConstraintType.FINISH_NO_EARLIER_THAN,
    "CS_FNLT": ConstraintType.FINISH_NO_LATER_THAN,
    "CS_MANDSTART": ConstraintType.MUST_START_ON,
    "CS_MANDFIN": ConstraintType.MUST_FINISH_ON,
}

_MSPDI_CONSTRAINTS: dict[int, ConstraintType] = {
    0: ConstraintType.AS_SOON_AS_POSSIBLE,
    1: ConstraintType.AS_LATE_AS_POSSIBLE,
    2: ConstraintType.MUST_START_ON,
    3: ConstraintType.MUST_FINISH_ON,
    4: ConstraintType.START_NO_EARLIER_THAN,
    5: ConstraintType.START_NO_LATER_THAN,
    6: ConstraintType.FINISH_NO_EARLIER_THAN,
    7: ConstraintType.FINISH_NO_LATER_THAN,
}

_XER_REL_TYPES: dict[str, Literal["FS", "SS", "FF", "SF"]] = {
    "PR_FS": "FS",
    "PR_SS": "SS",
    "PR_FF": "FF",
    "PR_SF": "SF",
    "FS": "FS",
    "SS": "SS",
    "FF": "FF",
    "SF": "SF",
}

_MSPDI_REL_TYPES: dict[int, Literal["FS", "SS", "FF", "SF"]] = {
    0: "FF",
    1: "FS",
    2: "SF",
    3: "SS",
}


def map_xer_constraint(raw: str | None) -> ConstraintType:
    key = (raw or "").strip().upper()
    return _XER_CONSTRAINTS.get(key, ConstraintType.AS_SOON_AS_POSSIBLE)


def map_mspdi_constraint(raw: int | str | None) -> ConstraintType:
    if raw is None or raw == "":
        return ConstraintType.AS_SOON_AS_POSSIBLE
    return _MSPDI_CONSTRAINTS.get(int(raw), ConstraintType.AS_SOON_AS_POSSIBLE)


def map_xer_rel_type(raw: str | None) -> Literal["FS", "SS", "FF", "SF"]:
    return _XER_REL_TYPES.get((raw or "PR_FS").strip().upper(), "FS")


def map_mspdi_rel_type(raw: int | str | None) -> Literal["FS", "SS", "FF", "SF"]:
    if raw is None or raw == "":
        return "FS"
    return _MSPDI_REL_TYPES.get(int(raw), "FS")


def map_xer_activity_type(
    raw: str | None,
) -> Literal["task", "start_milestone", "finish_milestone", "loe", "wbs_summary"]:
    key = (raw or "").strip().upper()
    if key in {"TT_MILE", "TT_STARTMILE"}:
        return "start_milestone"
    if key == "TT_FINMILE":
        return "finish_milestone"
    if key == "TT_LOE":
        return "loe"
    if key == "TT_WBS":
        return "wbs_summary"
    return "task"


def map_xer_lag_calendar(raw: str | None) -> LagCalendar:
    key = (raw or "").strip().lower()
    if "pred" in key:
        return LagCalendar.predecessor
    if "succ" in key:
        return LagCalendar.successor
    if "24" in key or "twenty" in key:
        return LagCalendar.twenty_four_hour
    return LagCalendar.project_default


def map_progressed_mode(raw: str | None) -> ProgressedMode:
    key = (raw or "").strip().lower()
    if "override" in key:
        return ProgressedMode.progress_override
    if "actual" in key:
        return ProgressedMode.actual_dates
    return ProgressedMode.retained_logic


def map_total_float_mode(raw: str | None) -> TotalFloatMode:
    key = (raw or "").strip().lower()
    if "start" in key:
        return TotalFloatMode.start
    if "small" in key or "min" in key:
        return TotalFloatMode.smallest
    return TotalFloatMode.finish


def classify_mspdi_milestones(
    activities: dict[str, Activity], relationships: Sequence[Relationship]
) -> None:
    """Refine MSPDI root milestones with successors and no predecessors to `start_milestone`."""
    has_pred = {rel.succ_ref for rel in relationships}
    has_succ = {rel.pred_ref for rel in relationships}
    for ref, act in list(activities.items()):
        if act.activity_type == "finish_milestone" and ref not in has_pred and ref in has_succ:
            activities[ref] = replace(act, activity_type="start_milestone")
