"""Step 3 tests: quote validity countdown in calendar & US federal business days (X10)."""

from __future__ import annotations

from datetime import date

from amber.specialists.bid_leveling.domain.validity import (
    compute_valid_until,
    compute_validity_record,
    days_remaining,
)


def test_business_days_skips_weekends_and_federal_holidays() -> None:
    # 2026-11-25 + 2 US business days skips Thanksgiving (Thu 2026-11-26) -> 2026-11-30 (Mon)
    vu = compute_valid_until(date(2026, 11, 25), 2, "business", None)
    assert vu == date(2026, 11, 30)
    assert vu is not None
    assert days_remaining(vu, date(2026, 11, 25), "business") == 2


def test_ambiguous_basis_uses_shorter_calendar_interpretation() -> None:
    rec = compute_validity_record(
        bidder_id="B1",
        bid_date=date(2026, 11, 16),
        validity_days=30,
        basis="unstated",
        stated_valid_until=None,
        as_of=date(2026, 12, 10),
        expected_award_date=date(2026, 12, 20),
        warn_days=14,
    )
    assert rec.ambiguous_basis is True
    # Calendar (shorter than 30 business days): Nov 16 + 30d = Dec 16 -> expired by Dec 20 award!
    assert rec.valid_until == date(2026, 12, 16)
    assert rec.expired_at_award is True
    assert rec.warn is True
