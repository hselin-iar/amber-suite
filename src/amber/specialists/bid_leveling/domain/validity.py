"""Quote validity expiration in calendar or US federal business days (X10, BL-13)."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, cast

import holidays  # pyright: ignore[reportMissingTypeStubs]

from amber.core.contract.tasks.bid_leveling import ValidityDayBasis
from amber.specialists.bid_leveling.models import ValidityRec

__all__ = ["compute_valid_until", "compute_validity_record", "days_remaining", "is_business_day"]

_US_HOLIDAYS_CACHE: dict[int, Any] = {}


def _us_holidays(year: int) -> Any:
    if year not in _US_HOLIDAYS_CACHE:
        _US_HOLIDAYS_CACHE[year] = cast(Any, holidays).country_holidays("US", years=[year])
    return _US_HOLIDAYS_CACHE[year]


def is_business_day(d: date) -> bool:
    """Return True when `d` is Monday-Friday and not a US federal holiday."""
    return d.weekday() < 5 and d not in _us_holidays(d.year)


def compute_valid_until(
    bid_date: date,
    validity_days: int | None,
    basis: ValidityDayBasis,
    stated: date | None,
) -> date | None:
    """Compute proposal valid_until date (`unstated` uses shorter calendar basis)."""
    if stated is not None:
        return stated
    if validity_days is None:
        return None
    if basis in ("calendar", "unstated"):
        return bid_date + timedelta(days=validity_days)

    cur = bid_date
    remaining = max(0, validity_days)
    while remaining > 0:
        cur += timedelta(days=1)
        if is_business_day(cur):
            remaining -= 1
    return cur


def days_remaining(
    valid_until: date,
    ref: date,
    basis: ValidityDayBasis,
) -> int:
    """Signed count of calendar or business days remaining from `ref` to `valid_until`."""
    if basis in ("calendar", "unstated"):
        return (valid_until - ref).days
    if valid_until == ref:
        return 0
    step = 1 if valid_until > ref else -1
    cur = ref
    count = 0
    while cur != valid_until:
        cur += timedelta(days=step)
        if is_business_day(cur):
            count += step
    return count


def compute_validity_record(
    *,
    bidder_id: str,
    bid_date: date,
    validity_days: int | None,
    basis: ValidityDayBasis,
    stated_valid_until: date | None,
    as_of: date,
    expected_award_date: date | None,
    warn_days: int,
) -> ValidityRec:
    """Build complete ValidityRec with as_of and award-date countdowns."""
    ambiguous = basis == "unstated" and stated_valid_until is None and validity_days is not None
    eff_basis: ValidityDayBasis = "calendar" if basis == "unstated" else basis
    vu = compute_valid_until(bid_date, validity_days, eff_basis, stated_valid_until)
    if vu is None:
        return ValidityRec(
            bidder_id=bidder_id,
            valid_until=None,
            validity_days=validity_days,
            basis=basis,
            days_remaining_at_as_of=None,
            days_remaining_at_award=None,
            expired_at_award=False,
            warn=False,
            ambiguous_basis=False,
            as_of=as_of,
            expected_award_date=expected_award_date,
        )

    rem_asof = days_remaining(vu, as_of, eff_basis)
    rem_award = (
        days_remaining(vu, expected_award_date, eff_basis)
        if expected_award_date is not None
        else None
    )
    expired = (rem_award is not None and rem_award < 0) or rem_asof < 0
    warn = expired or rem_asof <= warn_days or (rem_award is not None and rem_award <= warn_days)
    return ValidityRec(
        bidder_id=bidder_id,
        valid_until=vu,
        validity_days=validity_days,
        basis=basis,
        days_remaining_at_as_of=rem_asof,
        days_remaining_at_award=rem_award,
        expired_at_award=expired,
        warn=warn,
        ambiguous_basis=ambiguous,
        as_of=as_of,
        expected_award_date=expected_award_date,
    )
