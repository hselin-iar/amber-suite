from __future__ import annotations

from decimal import Decimal

import pytest

from amber.core.domain import parse_money


@pytest.mark.parametrize(
    ("raw", "value"),
    [
        ("$1,000,000", "1000000"),
        ("$1M", "1000000"),
        ("$2.5MM", "2500000"),
        ("$1,000K", "1000000"),
        ("USD 1,250.75", "1250.75"),
        ("($500)", "-500"),
        ("-$500", "-500"),
        ("$1.5 million", "1500000"),
    ],
)
def test_us_forms(raw: str, value: str) -> None:
    p = parse_money(raw, "us")
    assert p.value == Decimal(value)
    assert p.currency == "USD"
    assert p.ambiguity is False


def test_no_symbol_is_usd_ambiguous() -> None:
    p = parse_money("1,000,000", "us")
    assert (p.value, p.currency, p.ambiguity) == (Decimal(1000000), "USD", True)


def test_other_currency_needs_symbol() -> None:
    p = parse_money("€1.234,50", "eu")
    assert (p.value, p.currency, p.ambiguity) == (Decimal("1234.50"), "EUR", False)
    assert parse_money("CAD 10", "us").currency == "CAD"


def test_decimal_comma_by_locale() -> None:
    p = parse_money("€12,50", "eu")
    assert p.value == Decimal("12.50")
    assert p.ambiguity is False
    p = parse_money("€12,50", "us")
    assert p.value == Decimal("12.50")
    assert p.ambiguity is True


def test_three_digit_group_is_ambiguous_in_eu() -> None:
    p = parse_money("€1,000", "eu")
    assert p.value == Decimal("1.000")
    assert p.ambiguity is True
    p = parse_money("$1,000", "us")
    assert p.value == Decimal(1000)
    assert p.ambiguity is False


def test_normalised_form() -> None:
    assert parse_money("$1M", "us").normalised == "USD 1000000"


@pytest.mark.parametrize("raw", ["", "abc", "$", "1.2.3,4,5x"])
def test_unparseable(raw: str) -> None:
    p = parse_money(raw, "us")
    assert p.value is None
    assert p.ambiguity is True
    assert p.normalised == ""
