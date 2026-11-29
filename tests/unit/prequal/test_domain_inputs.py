from datetime import date
from decimal import Decimal

from hypothesis import given
from hypothesis import strategies as st

from amber.specialists.prequal.domain.dates import is_expired_on, parse_date
from amber.specialists.prequal.domain.money import parse_money
from amber.specialists.prequal.domain.safety import SafetyYearInput, compute_safety_rates


def test_dates() -> None:
    assert parse_date("03/04/2026", "unknown", None).ambiguity
    assert parse_date("03/04/2026", "unknown", "MM/DD/YYYY").value == date(2026, 3, 4)
    assert parse_date("2026-02-29", "iso", None).value is None
    assert not is_expired_on(date(2026, 4, 1), date(2026, 4, 1))


def test_money() -> None:
    assert parse_money("$1,000,000", "us").value == Decimal(1000000)
    assert parse_money("1M", "us").value == Decimal(1000000)
    assert parse_money("1,000K", "us").value == Decimal(1000000)
    assert parse_money("EUR 1.000,50", "eu").value == Decimal("1000.50")
    assert parse_money("1,000", "unknown").ambiguity


def test_safety_pools_counts_and_hours() -> None:
    result = compute_safety_rates(
        [
            SafetyYearInput(2023, Decimal(200000), 0, 1, 0, 1),
            SafetyYearInput(2024, Decimal(100000), 0, 1, 0, 0),
            SafetyYearInput(2025, None, 0, 50, 0, 0),
        ]
    )
    assert result.trir_3yr == Decimal("2.00")
    assert result.dart_3yr == Decimal("1.33")
    assert result.missing_hours_years == (2025,)


@given(
    st.integers(1, 2000000),
    st.tuples(st.integers(0, 100), st.integers(0, 100), st.integers(0, 100), st.integers(0, 100)),
)
def test_trir_never_below_dart(hours: int, cases: tuple[int, int, int, int]) -> None:
    result = compute_safety_rates([SafetyYearInput(2025, Decimal(hours), *cases)])
    assert result.trir_by_year[2025] >= result.dart_by_year[2025]
