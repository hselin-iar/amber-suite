"""Money parsing (DOC3-prequalification). Decimal only; currency is never guessed beyond USD."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Final, Literal

__all__ = ["ParsedMoney", "parse_money"]


@dataclass(frozen=True, slots=True)
class ParsedMoney:
    value: Decimal | None
    currency: str
    normalised: str
    ambiguity: bool


_SYMBOLS: Final = {
    "US$": "USD",
    "CA$": "CAD",
    "C$": "CAD",
    "A$": "AUD",
    "$": "USD",
    "€": "EUR",
    "£": "GBP",
    "¥": "JPY",
}
_CODES: Final = ("USD", "CAD", "EUR", "GBP", "AUD", "JPY", "CHF", "MXN")
_MULTIPLIERS: Final = {
    "k": Decimal(1_000),
    "thousand": Decimal(1_000),
    "m": Decimal(1_000_000),
    "mm": Decimal(1_000_000),
    "million": Decimal(1_000_000),
    "b": Decimal(1_000_000_000),
    "bn": Decimal(1_000_000_000),
    "billion": Decimal(1_000_000_000),
}
_SYMBOL_RE: Final = re.compile(
    "|".join(re.escape(s) for s in sorted(_SYMBOLS, key=len, reverse=True))
)
_CODE_RE: Final = re.compile(r"\b(" + "|".join(_CODES) + r")\b", re.IGNORECASE)
_BODY: Final = re.compile(r"^(?P<num>[\d.,]*\d[\d.,]*)\s*(?P<mult>[a-z]+)?$", re.IGNORECASE)
_FAIL: Final = ParsedMoney(None, "", "", True)


def _number(num: str, locale_hint: str) -> tuple[Decimal, bool] | None:
    """Digits with separators to (value, ambiguity)."""
    eu = locale_hint == "eu"
    has_dot, has_comma = "." in num, "," in num
    ambiguity = False
    if has_dot and has_comma:
        decimal = "." if num.rfind(".") > num.rfind(",") else ","
        group = "," if decimal == "." else "."
        if num.count(decimal) > 1 or num.rfind(group) > num.rfind(decimal):
            return None
        cleaned = num.replace(group, "").replace(decimal, ".")
    elif has_dot or has_comma:
        sep = "." if has_dot else ","
        head, _, tail = num.rpartition(sep)
        if num.count(sep) > 1:
            if len(tail) != 3 or not all(len(p) == 3 for p in num.split(sep)[1:]):
                return None
            cleaned = num.replace(sep, "")
        else:
            decimal_sep = "," if eu else "."
            if sep == decimal_sep:
                ambiguity = len(tail) == 3 and sep == ","
                cleaned = f"{head}.{tail}"
            elif len(tail) == 3 and sep == ",":
                cleaned = f"{head}{tail}"
            elif len(tail) == 3:
                cleaned = f"{head}{tail}"
                ambiguity = True
            else:
                cleaned = f"{head}.{tail}"
                ambiguity = True
    else:
        cleaned = num
    try:
        return Decimal(cleaned), ambiguity
    except InvalidOperation:
        return None


def parse_money(raw: str, locale_hint: Literal["us", "iso", "eu", "unknown"]) -> ParsedMoney:
    """Parse `$1,000,000`, `1M`, `1,000K`, `(500)` and decimal-comma amounts.

    No currency symbol or code means USD with `ambiguity=True`. A separator that could be a
    thousands or a decimal mark (`1,000` read in an EU locale, `12,50` read in a US one, an
    unknown locale) sets `ambiguity=True`. Unparseable text gives value None and ambiguity True.
    """
    text = raw.strip().replace("\u00a0", " ").replace("\u202f", " ")
    negative = text.startswith("(") and text.endswith(")")
    if negative:
        text = text[1:-1].strip()
    if text.startswith("-"):
        negative = True
        text = text[1:].strip()
    currency: str | None = None
    code = _CODE_RE.search(text)
    if code:
        currency = code.group(1).upper()
        text = (text[: code.start()] + " " + text[code.end() :]).strip()
    sym = _SYMBOL_RE.search(text)
    if sym:
        currency = currency or _SYMBOLS[sym.group(0)]
        text = (text[: sym.start()] + " " + text[sym.end() :]).strip()
    if text.startswith("-"):
        negative = True
        text = text[1:].strip()
    text = re.sub(r"(?<=\d) (?=\d{3}\b)", "", text)
    body = _BODY.match(text)
    if body is None:
        return _FAIL
    mult = body["mult"]
    factor = Decimal(1)
    if mult:
        found = _MULTIPLIERS.get(mult.lower())
        if found is None:
            return _FAIL
        factor = found
    parsed = _number(body["num"], locale_hint)
    if parsed is None:
        return _FAIL
    value, ambiguity = parsed
    value *= factor
    if negative:
        value = -value
    if locale_hint == "unknown" and ("," in body["num"] or "." in body["num"]):
        ambiguity = True
    if currency is None:
        currency, ambiguity = "USD", True
    return ParsedMoney(value, currency, f"{currency} {value:f}", ambiguity)
