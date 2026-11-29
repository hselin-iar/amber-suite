"""normalize + numbers: ligatures, hyphenation, unicode minus, locale, decimal fidelity."""

from __future__ import annotations

from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from amber.core.evidence.normalize import normalize_prose, normalize_quote
from amber.core.evidence.numbers import cross_check, parse_decimal, parse_numbers


def test_normalize_ligature_hyphenation_minus_whitespace() -> None:
    assert normalize_quote("ﬁre  rated\ttrans-\nmission") == "fire rated transmission"
    assert normalize_quote("\u22123.5 °C") == "-3.5 °C"
    assert normalize_quote("10-\n20 days") == "10- 20 days"  # digits never joined
    assert normalize_quote("soft­hyphen") == "softhyphen"
    assert normalize_prose("Fire RATED") == "fire rated"


@pytest.mark.parametrize(
    ("text", "locale", "value", "ambiguous"),
    [
        ("1,234.50", "us", Decimal("1234.50"), False),
        ("1.234,56", "eu", Decimal("1234.56"), False),
        ("1.234,56", "us", Decimal("1234.56"), False),  # structure settles it
        ("0,15", "us", Decimal("0.15"), False),
        ("12.070", "us", Decimal("12.070"), False),
        ("1.234", "auto", Decimal("1.234"), True),
        ("1.234", "eu", Decimal("1234"), False),
        ("1,234", "auto", Decimal("1234"), True),
        ("1,234", "eu", Decimal("1.234"), False),
        ("1\u202f234,5", "eu", Decimal("1234.5"), False),
    ],
)
def test_parse_decimal_locale(text: str, locale: str, value: Decimal, ambiguous: bool) -> None:
    assert parse_decimal(text, locale) == (value, ambiguous)  # type: ignore[arg-type]


def test_parse_numbers_units_and_sign() -> None:
    nums = parse_numbers("Response time 15 s max; ambient \u22123.5 °F, range 10-20 kW")
    got = [(n.value, n.unit) for n in nums]
    assert got == [
        (Decimal(15), "second"),
        (Decimal("-3.5"), "degree_Fahrenheit"),
        (Decimal(10), None),
        (Decimal(20), "kilowatt"),
    ]


@given(
    st.decimals(min_value=Decimal("-99999"), max_value=Decimal("99999"), places=3, allow_nan=False)
)
def test_decimal_canary_parse_is_exact(value: Decimal) -> None:
    """Any printed decimal parses to exactly its value and its characters survive (canary)."""
    printed = f"{value:,.3f}"
    nums = parse_numbers(f"value {printed} mm")
    assert len(nums) == 1
    assert nums[0].value == value
    assert nums[0].raw.replace("-", "") == printed.replace("-", "")
    assert cross_check(printed, ["value", printed, "mm"])


def test_cross_check_catches_corruption() -> None:
    assert not cross_check("12.070", ["12.07"])
    assert not cross_check("1,234.50", ["1.234,50"])
    assert cross_check("0.15", ["0.15"])
