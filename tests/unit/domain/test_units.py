from __future__ import annotations

from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from amber.core.domain import (
    Quantity,
    UnitMismatch,
    convert,
    normalise_unit,
    quantities_equal,
    same_dimension,
)


@pytest.mark.parametrize(
    ("raw", "other"),
    [
        ("sec", "s"),
        ("seconds", "s"),
        ("°F", "deg F"),
        ("in.", "in"),
        ('"', "inches"),
        ("lbs", "lb"),
        ("TR", "tons"),
        ("kVA", "KVA"),
    ],
)
def test_messy_aliases_share_a_canonical_form(raw: str, other: str) -> None:
    a, b = normalise_unit(raw), normalise_unit(other)
    assert a is not None
    assert a == b


@pytest.mark.parametrize(
    "raw", ["kW", "dBA", "%", "psi", "kPa", "mm", "ft", "kA", "°C", "ton_refrigeration"]
)
def test_known_units_normalise(raw: str) -> None:
    assert normalise_unit(raw) is not None


@pytest.mark.parametrize("raw", ["", "  ", "frobnicate", "kVAx"])
def test_unknown_unit_is_none(raw: str) -> None:
    assert normalise_unit(raw) is None


def test_kva_is_not_kw() -> None:
    assert not same_dimension("kVA", "kW")
    with pytest.raises(UnitMismatch):
        convert(Decimal(1), "kVA", "kW")
    assert not quantities_equal(Quantity(Decimal(5), "kVA"), Quantity(Decimal(5), "kW"))


def test_same_dimension_unknown_is_false() -> None:
    assert not same_dimension("kW", "zzz")


def test_ton_refrigeration_to_kw() -> None:
    assert same_dimension("TR", "kW")
    out = convert(Decimal(1), "ton_refrigeration", "kW")
    assert abs(out - Decimal("3.516853")) < Decimal("0.000001")


def test_amps_and_pressure() -> None:
    assert convert(Decimal(2), "kA", "A") == Decimal(2000)
    assert convert(Decimal(1), "in", "mm") == Decimal("25.4")
    assert abs(convert(Decimal(100), "psi", "kPa") - Decimal("689.4757293")) < Decimal("0.0001")


def test_temperature_affine() -> None:
    assert convert(Decimal(212), "°F", "°C") == Decimal(100)
    assert convert(Decimal(0), "°C", "°F") == Decimal(32)
    assert convert(Decimal(-40), "°F", "°C") == Decimal(-40)


def test_dimension_mismatch_raises() -> None:
    with pytest.raises(UnitMismatch):
        convert(Decimal(1), "psi", "mm")
    assert issubclass(UnitMismatch, ValueError)


def test_quantities_equal_tolerance() -> None:
    a = Quantity(Decimal("25.4"), "mm")
    assert quantities_equal(a, Quantity(Decimal(1), "in"))
    assert not quantities_equal(a, Quantity(Decimal("1.01"), "in"))
    assert quantities_equal(a, Quantity(Decimal("1.01"), "in"), tolerance=Decimal("0.3"))


def test_dba_is_not_percent() -> None:
    assert not same_dimension("dBA", "%")


@given(
    st.decimals(min_value=Decimal(-1000), max_value=Decimal(1000), places=3),
    st.sampled_from([("psi", "kPa"), ("ft", "mm"), ("°F", "°C"), ("kA", "A"), ("lb", "kg")]),
)
def test_round_trip_is_identity(value: Decimal, pair: tuple[str, str]) -> None:
    there = convert(value, pair[0], pair[1])
    back = convert(there, pair[1], pair[0])
    assert abs(back - value) <= Decimal("1e-15")


@given(st.decimals(min_value=Decimal(1), max_value=Decimal(10000), places=2))
def test_kva_never_equals_kw(value: Decimal) -> None:
    assert not quantities_equal(Quantity(value, "kVA"), Quantity(value, "kW"))
