"""Lag conversion to signed working days (DOC3 §P.3.2)."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from amber.core.contract.tasks.schedule_risk import LagCalendar
from amber.specialists.schedule_risk.models import WorkCalendar

__all__ = ["lag_to_working_days"]


def _hours_per_day(cal: WorkCalendar) -> Decimal:
    if cal.hours_per_day <= 0:
        raise ValueError(f"calendar {cal.calendar_id!r} hours_per_day must be > 0")
    return cal.hours_per_day


def lag_to_working_days(
    raw: Decimal,
    unit: str,
    lag_cal: LagCalendar,
    pred_cal: WorkCalendar,
    succ_cal: WorkCalendar,
    project_cal: WorkCalendar,
    *,
    pred_duration_wd: Decimal | None = None,
) -> tuple[Decimal, bool]:
    """Convert raw lag (`hours`, `tenths_of_minute`, `wd`, `percent`) to signed working days.

    Returns `(lag_wd, lag_is_percent)`.
    """
    if unit == "percent":
        if pred_duration_wd is None:
            raise ValueError("pred_duration_wd is required for percent lag conversion")
        lag_wd = (raw / Decimal("100")) * pred_duration_wd
        return lag_wd.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), True

    if unit == "wd":
        return raw, False

    if lag_cal == LagCalendar.twenty_four_hour:
        divisor = Decimal("24")
    elif lag_cal == LagCalendar.predecessor:
        divisor = _hours_per_day(pred_cal)
    elif lag_cal == LagCalendar.successor:
        divisor = _hours_per_day(succ_cal)
    else:
        divisor = _hours_per_day(project_cal)

    if unit == "hours":
        hours = raw
    elif unit == "tenths_of_minute":
        hours = raw / Decimal("600")
    else:
        raise ValueError(f"unsupported lag unit: {unit!r}")

    return (hours / divisor).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP), False
