"""Unit normalisation and exact Decimal conversion over pint (DOC3-compliance §P.9).

kVA is a dimension of its own (apparent power), so it never converts to kW. Dimension, not the
unit string, decides whether two quantities are comparable.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from functools import cache

import pint

__all__ = [
    "Quantity",
    "UnitMismatch",
    "convert",
    "normalise_unit",
    "quantities_equal",
    "same_dimension",
]


class UnitMismatch(ValueError):
    """Two units (or a unit and unknown text) have different dimensions."""


@dataclass(frozen=True, slots=True)
class Quantity:
    value: Decimal
    unit: str


@cache
def _ureg() -> pint.UnitRegistry:
    reg = pint.UnitRegistry(
        non_int_type=Decimal,  # pyright: ignore[reportArgumentType]
        autoconvert_offset_to_baseunit=True,
    )
    reg.define("apparent_voltampere = [apparent_power]")
    reg.define("sound_level_a = [sound_pressure_level_a]")
    return reg


_ALIASES: dict[str, str] = {
    "s": "second",
    "sec": "second",
    "secs": "second",
    "second": "second",
    "seconds": "second",
    "min": "minute",
    "mins": "minute",
    "minute": "minute",
    "minutes": "minute",
    "h": "hour",
    "hr": "hour",
    "hrs": "hour",
    "hour": "hour",
    "hours": "hour",
    "day": "day",
    "days": "day",
    "in": "inch",
    "in.": "inch",
    "inch": "inch",
    "inches": "inch",
    '"': "inch",
    "''": "inch",
    "ft": "foot",
    "ft.": "foot",
    "foot": "foot",
    "feet": "foot",
    "'": "foot",
    "lb": "pound",
    "lbs": "pound",
    "lb.": "pound",
    "pound": "pound",
    "pounds": "pound",
    "°f": "degree_Fahrenheit",
    "deg f": "degree_Fahrenheit",
    "degf": "degree_Fahrenheit",
    "fahrenheit": "degree_Fahrenheit",
    "º f": "degree_Fahrenheit",
    "ºf": "degree_Fahrenheit",
    "°c": "degree_Celsius",
    "deg c": "degree_Celsius",
    "degc": "degree_Celsius",
    "celsius": "degree_Celsius",
    "ºc": "degree_Celsius",
    "%": "percent",
    "pct": "percent",
    "percent": "percent",
    "dba": "sound_level_a",
    "db(a)": "sound_level_a",
    "db a": "sound_level_a",
    "tr": "ton_of_refrigeration",
    "ton": "ton_of_refrigeration",
    "tons": "ton_of_refrigeration",
    "ton_refrigeration": "ton_of_refrigeration",
    "tons refrigeration": "ton_of_refrigeration",
    "ton of refrigeration": "ton_of_refrigeration",
    "tons of refrigeration": "ton_of_refrigeration",
    "btu/h": "british_thermal_unit / hour",
    "btu/hr": "british_thermal_unit / hour",
    "btuh": "british_thermal_unit / hour",
    "gpm": "gallon / minute",
    "cfm": "foot ** 3 / minute",
}
"""Messy text (lower-cased) to a pint expression. Ambiguous spellings are resolved for the
building-systems context the verifier works in: "ton" is a ton of refrigeration."""

_VA = re.compile(r"^(?P<p>[kKmM]?)(?:va|VA|vA|Va)$")
_VA_PREFIX = {"": "", "k": "kilo", "K": "kilo", "m": "milli", "M": "mega"}


def _canonical(expr: str) -> str | None:
    try:
        return str(_ureg().parse_units(expr))
    except (pint.errors.PintError, AttributeError, TypeError, ValueError):
        return None


def normalise_unit(raw: str) -> str | None:
    """Canonical pint unit string for messy unit text, or None if unknown."""
    text = " ".join(raw.split())
    if not text:
        return None
    va = _VA.match(text)
    if va:
        return _canonical(_VA_PREFIX[va["p"]] + "apparent_voltampere")
    # Anything else that pint would read as volt-ampere would be power: refuse it.
    mapped = _ALIASES.get(text.lower())
    if mapped is not None:
        return _canonical(mapped)
    canon = _canonical(text.replace(" ", "_")) if " " in text else _canonical(text)
    if canon is None or "volt_ampere" in canon:
        return None
    return canon


_KELVIN: dict[str, tuple[Fraction, Fraction]] = {
    "kelvin": (Fraction(0), Fraction(1)),
    "degree_Celsius": (Fraction(27315, 100), Fraction(1)),
    "degree_Fahrenheit": (Fraction(45967, 100), Fraction(5, 9)),
}
"""unit -> (offset, scale), with kelvin = (x + offset) * scale."""


def _affine(value: Decimal, src: str, dst: str) -> Decimal:
    """Exact rational temperature conversion (pint's offset path loses the last digits)."""
    s_off, s_scale = _KELVIN[src]
    d_off, d_scale = _KELVIN[dst]
    out = (Fraction(value) + s_off) * s_scale / d_scale - d_off
    return Decimal(out.numerator) / Decimal(out.denominator)


def _dims(unit: str) -> object:
    return _ureg().parse_units(unit).dimensionality


def same_dimension(a: str, b: str) -> bool:
    ua, ub = normalise_unit(a), normalise_unit(b)
    if ua is None or ub is None:
        return False
    return _dims(ua) == _dims(ub)


def convert(value: Decimal, from_unit: str, to_unit: str) -> Decimal:
    """Exact Decimal conversion; temperatures are affine. Raises UnitMismatch."""
    src, dst = normalise_unit(from_unit), normalise_unit(to_unit)
    if src is None:
        raise UnitMismatch(f"unknown unit: {from_unit!r}")
    if dst is None:
        raise UnitMismatch(f"unknown unit: {to_unit!r}")
    if _dims(src) != _dims(dst):
        raise UnitMismatch(f"{from_unit!r} and {to_unit!r} have different dimensions")
    if src in _KELVIN and dst in _KELVIN:
        return _affine(value, src, dst)
    reg = _ureg()
    result: object = reg.Quantity(value, src).to(dst).magnitude  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    if not isinstance(result, Decimal):
        raise TypeError("pint did not return a Decimal")
    return result


def quantities_equal(a: Quantity, b: Quantity, tolerance: Decimal = Decimal(0)) -> bool:
    """True when b, converted into a's unit, is within `tolerance` of a (0 means exact).

    Quantities of different dimensions are never equal.
    """
    try:
        converted = convert(b.value, b.unit, a.unit)
    except UnitMismatch:
        return False
    return abs(converted - a.value) <= tolerance
