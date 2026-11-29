"""Numeric parsing with locale and unit capture (DOC3-overall §3.3).

Every number is a `Decimal` built from the printed digits, never via `float`, so `12.070`,
`0.15` and `1,234.50` survive exactly. A separator that the locale cannot settle (`1.234` with
no locale) is reported `ambiguous`; the verifier never guesses one into a pass.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Literal

from amber.core.domain.units import normalise_unit
from amber.core.evidence.normalize import bounded_find, normalize_quote

__all__ = ["Locale", "ParsedNumber", "cross_check", "parse_decimal", "parse_numbers"]

Locale = Literal["us", "eu", "auto"]

_NUMBER = re.compile(
    r"(?<![\w.,\u202f])"
    r"(?P<sign>[-+])?"
    r"(?P<body>\d{1,3}(?:[,.\u202f]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?|[.,]\d+)"
    r"(?![\d])"
)
_UNIT_AFTER = re.compile(r"\s?(?P<w1>°\s?[CFK]|[^\s\d,;:()\[\]]+)(?:\s(?P<w2>[^\s\d,;:()\[\]]+))?")
_GROUPED_COMMA = re.compile(r"^\d{1,3}(?:,\d{3})+$")
_GROUPED_DOT = re.compile(r"^\d{1,3}(?:\.\d{3})+$")


@dataclass(frozen=True)
class ParsedNumber:
    value: Decimal
    raw: str
    """The printed characters (sign included), after quote normalisation."""
    span: tuple[int, int]
    """[start, end) in the normalised text."""
    unit: str | None
    """Canonical unit (`amber.core.domain.units.normalise_unit`) of the word(s) after it."""
    unit_raw: str | None
    ambiguous: bool


def parse_decimal(body: str, locale: Locale = "us") -> tuple[Decimal, bool] | None:
    """Digits with separators -> (value, ambiguous). None when the string is not a number."""
    s = body.replace("\u202f", "")
    ambiguous = False
    if "," in s and "." in s:
        dec = "," if s.rfind(",") > s.rfind(".") else "."
        group = "." if dec == "," else ","
        int_part, _, frac = s.rpartition(dec)
        if not re.fullmatch(r"\d{1,3}(?:" + re.escape(group) + r"\d{3})*", int_part):
            return None
        s = int_part.replace(group, "") + "." + frac
    elif "," in s:
        if _GROUPED_COMMA.match(s):
            if locale == "eu" and s.count(",") == 1:
                s = s.replace(",", ".")
            else:
                ambiguous = locale == "auto" and s.count(",") == 1
                s = s.replace(",", "")
        else:
            if s.count(",") > 1:
                return None
            s = s.replace(",", ".")
    elif "." in s:
        if s.count(".") > 1:
            if not _GROUPED_DOT.match(s):
                return None
            s = s.replace(".", "")
        elif _GROUPED_DOT.match(s):
            if locale == "eu":
                s = s.replace(".", "")
            else:
                ambiguous = locale == "auto"
    if s.startswith("."):
        s = "0" + s
    try:
        return Decimal(s), ambiguous
    except InvalidOperation:
        return None


def _unit_after(text: str, end: int) -> tuple[str | None, str | None]:
    m = _UNIT_AFTER.match(text, end)
    if m is None:
        return None, None
    w1 = m.group("w1").rstrip(".,;")
    w2 = m.group("w2")
    candidates: list[str] = []
    if w2:
        candidates.append(f"{w1} {w2.rstrip('.,;')}")
    candidates.append(w1)
    if w1.endswith("."):
        candidates.append(w1[:-1])
    for raw in candidates:
        unit = normalise_unit(raw)
        if unit is not None:
            return unit, raw
    return None, None


def parse_numbers(text: str, locale: Locale = "us") -> list[ParsedNumber]:
    """All numbers in `text` (normalised first), each with its unit when one follows."""
    norm = normalize_quote(text)
    out: list[ParsedNumber] = []
    for m in _NUMBER.finditer(norm):
        parsed = parse_decimal(m.group("body"), locale)
        if parsed is None:
            continue
        value, ambiguous = parsed
        if m.group("sign") == "-":
            value = -value
        unit, unit_raw = _unit_after(norm, m.end())
        out.append(
            ParsedNumber(
                value=value,
                raw=m.group(0),
                span=(m.start(), m.end()),
                unit=unit,
                unit_raw=unit_raw,
                ambiguous=ambiguous,
            )
        )
    return out


def cross_check(raw: str, words: Iterable[str]) -> bool:
    """True when the printed number `raw` appears verbatim among the raw words.

    The decimal-corruption canary: a parser that rewrote `12.070` as `12.07`, or a comma as a
    dot, fails here because the comparison is on characters, not values.
    """
    needle = normalize_quote(raw)
    items = [normalize_quote(w) for w in words]
    return any(w == needle for w in items) or bounded_find(needle, " ".join(items)) >= 0
