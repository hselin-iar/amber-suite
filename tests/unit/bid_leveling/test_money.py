"""Step 3 tests: strict money parsing (babel + price-parser) and money_in_text (DOC3 X12)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from amber.specialists.bid_leveling.domain.money import (
    money_in_text,
    parse_amount,
    quantize_amount,
)


def test_parse_amount_strict_cross_check() -> None:
    p = parse_amount("$1,234,567.89", locale_hint="en_US", currency_hint="USD")
    assert p is not None
    assert p.amount == Decimal("1234567.89")
    assert p.currency == "USD"

    p2 = parse_amount("USD 450,000.50", locale_hint="en_US", currency_hint="USD")
    assert p2 is not None
    assert p2.amount == Decimal("450000.50")


def test_homoglyph_rejected() -> None:
    # X12: price_parser alone sees '4.62', strict babel raises NumberFormatError -> None
    assert parse_amount("4,62O,000", locale_hint="en_US", currency_hint="USD") is None
    assert parse_amount("", locale_hint="en_US", currency_hint="USD") is None
    assert parse_amount("TBD", locale_hint="en_US", currency_hint="USD") is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Base price includes $45,000 freight.", True),
        ("Adder of USD 12,500 applies.", True),
        ("Extended 1,250,000 lump sum.", True),
        ("Delivery is 24 to 28 weeks ARO.", False),
        ("Section 26 32 15 standby generator set.", False),
    ],
)
def test_money_in_text(text: str, expected: bool) -> None:
    assert money_in_text(text) is expected


def test_quantize_half_up() -> None:
    assert quantize_amount(Decimal("10.005"), "USD") == Decimal("10.01")
    assert quantize_amount(Decimal("100.4"), "JPY") == Decimal("100")
