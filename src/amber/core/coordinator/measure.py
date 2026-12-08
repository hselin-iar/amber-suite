"""Two written values compared in their units, without a model.

A model reads what a document says; whether one number meets another is arithmetic, and it is only
done when both units are known. Where a unit is missing or the quantities differ in kind, the
answer is "unclear", never "meets" or "differs"."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

from amber.core.domain.units import convert, normalise_unit, same_dimension

__all__ = ["judge"]

_AMOUNT = re.compile(
    r"(?<![A-Za-z\d.,])(\d[\d,]*(?:\.\d+)?)"
    r"(?:\s*(%|°\s?[CF]\b|deg\s?[CF]\b|dB\(A\)|\"|[A-Za-z]+(?:/[A-Za-z]+)?))?"
)
# Words that follow a number without measuring it, some of which are also obscure units.
_NOT_UNITS = frozenset({"a", "at", "as", "phase", "ph", "pole", "poles", "wire", "unit", "units"})
_AT_LEAST = re.compile(
    r"minimum|\bmin\b|at least|no(?:t)? less than|\bor (?:more|greater|higher)\b|>=|≥"
)
_AT_MOST = re.compile(
    r"maximum|\bmax\b|not (?:to )?exceed|no(?:t)? (?:more|greater) than|\bor less\b|\bup to\b"
    r"|(?<!not )(?<!no )\bless than|<=|≤"
)
_ROUNDING = Decimal("0.005")  # a converted figure may be rounded; the same unit may not


@dataclass(frozen=True)
class _Amount:
    value: Decimal
    unit: str | None  # as written, only when it is a unit that can be converted


def _unit(raw: str) -> str | None:
    if not raw or raw in _NOT_UNITS:
        return None
    text = re.sub(r"^(?i:(k?v))(?i:ac|dc)$", r"\1", raw)  # VDC, Vac
    text = re.sub(r"^e(?=[kM]W$)|(?<=[kM]W)e$", "", text)  # ekW, kWe: electrical output
    text = {"hz": "Hz", "HZ": "Hz", "v": "V", "KW": "kW"}.get(text, text)
    spellings = (text, text.lower()) if len(text) > 2 else (text,)  # "Volts", "RPM"
    return next((u for u in spellings if normalise_unit(u) is not None), None)


def _amounts(text: str) -> list[_Amount]:
    return [_Amount(Decimal(n.replace(",", "")), _unit(u or "")) for n, u in _AMOUNT.findall(text)]


def _bound(name: str, required: str, quote: str) -> str:
    """ "min", "max" or "" for a requirement; its sentence counts only if it holds one number."""
    for words in (f"{name} {required}", quote if len(_AMOUNT.findall(quote)) == 1 else ""):
        low, high = _AT_LEAST.search(words.casefold()), _AT_MOST.search(words.casefold())
        if bool(low) != bool(high):
            return "min" if low else "max"
    return ""


def judge(
    name: str,
    required: str,
    offered: str,
    said: str,
    quote: str = "",
    *,
    strict_exact: bool = False,
) -> str:
    """ "yes", "no" or "unclear": the reading `said`, corrected where numbers decide it."""
    wanted, got = _amounts(required), _amounts(offered)
    if not wanted or not got:
        return said
    if len(wanted) != 1 or len(got) != 1:
        # Several figures are not one measurement. The one case refused is a measured limit
        # answered by bare figures, such as inches against a row of unlabelled dimensions.
        bare = len(wanted) == 1 and wanted[0].unit and not any(b.unit for b in got)
        return "unclear" if bare and wanted[0].value not in {b.value for b in got} else said
    need, have = wanted[0], got[0]
    if need.unit is None and have.unit is None:
        return said
    if need.unit is None or have.unit is None:
        # a percentage may be written as a fraction: 80 percent is 0.8
        if normalise_unit(need.unit or "") == "percent" and have.value <= 1:
            return said if have.value * 100 == need.value else "unclear"
        return said if need.value == have.value else "unclear"
    if not same_dimension(need.unit, have.unit):
        return "unclear"
    value = convert(have.value, have.unit, need.unit)
    converted = normalise_unit(need.unit) != normalise_unit(have.unit)
    slack = abs(need.value) * _ROUNDING if converted else Decimal(0)
    bound = _bound(name, required, quote)
    if bound == "min":
        return "yes" if value >= need.value - slack else "no"
    if bound == "max":
        return "yes" if value <= need.value + slack else "no"
    return "yes" if abs(value - need.value) <= slack else ("no" if strict_exact else said)
