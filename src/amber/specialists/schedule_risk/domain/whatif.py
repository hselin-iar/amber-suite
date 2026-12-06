"""What-if overrides over immutable ScheduleModel copies (DOC3 §P.3.2)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import date
from decimal import Decimal

from amber.core.contract.tasks.schedule_risk import ConstraintType
from amber.specialists.schedule_risk.domain.calendars import workdays_between
from amber.specialists.schedule_risk.models import (
    CpmResult,
    Override,
    Relationship,
    ScheduleModel,
    WorkCalendar,
)

__all__ = ["apply_overrides", "delay_override", "finish_effect"]


def apply_overrides(model: ScheduleModel, overrides: Sequence[Override]) -> ScheduleModel:
    """Return a modified shallow-copied ScheduleModel; `model` is never mutated."""
    if not overrides:
        return model
    activities = dict(model.activities)
    relationships: list[Relationship] = list(model.relationships)
    for ov in overrides:
        if ov.kind == "duration_wd" and ov.activity_ref in activities:
            if not isinstance(ov.value, Decimal):
                raise TypeError("duration_wd override requires a Decimal value")
            act = activities[ov.activity_ref]
            activities[ov.activity_ref] = replace(act, remaining_duration_wd=ov.value)
        elif ov.kind == "lag_wd" and ov.pred_ref and ov.succ_ref:
            if not isinstance(ov.value, Decimal):
                raise TypeError("lag_wd override requires a Decimal value")
            relationships = [
                replace(rel, lag_wd=ov.value)
                if rel.pred_ref == ov.pred_ref and rel.succ_ref == ov.succ_ref
                else rel
                for rel in relationships
            ]
        elif ov.kind == "finish_no_earlier_than" and ov.activity_ref in activities:
            if not isinstance(ov.value, date):
                raise TypeError("finish_no_earlier_than override requires a date value")
            act = activities[ov.activity_ref]
            if act.constraint_type == ConstraintType.AS_SOON_AS_POSSIBLE:
                activities[ov.activity_ref] = replace(
                    act,
                    constraint_type=ConstraintType.FINISH_NO_EARLIER_THAN,
                    constraint_date=ov.value,
                )
            else:
                activities[ov.activity_ref] = replace(
                    act,
                    secondary_constraint_type=ConstraintType.FINISH_NO_EARLIER_THAN,
                    secondary_constraint_date=ov.value,
                )
        elif ov.kind == "remove_constraint" and ov.activity_ref in activities:
            act = activities[ov.activity_ref]
            activities[ov.activity_ref] = replace(
                act,
                constraint_type=ConstraintType.AS_SOON_AS_POSSIBLE,
                constraint_date=None,
                secondary_constraint_type=None,
                secondary_constraint_date=None,
            )
    return replace(model, activities=activities, relationships=tuple(relationships))


def delay_override(deliver_ref: str, avail: date, reason: str = "what_if:delay") -> Override:
    """Construct a finish_no_earlier_than override on `deliver_ref` at `avail`."""
    return Override(
        kind="finish_no_earlier_than",
        activity_ref=deliver_ref,
        pred_ref=None,
        succ_ref=None,
        value=avail,
        reason=reason,
    )


def finish_effect(project_cal: WorkCalendar, base: CpmResult, changed: CpmResult) -> int:
    """Working days finish moved later, clamped at 0."""
    return max(0, workdays_between(project_cal, base.finish_date, changed.finish_date))
