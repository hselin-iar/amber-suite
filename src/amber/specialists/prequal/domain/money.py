"""Parse stated financial amounts without binary floating point or FX inference."""

import re
from dataclasses import dataclass
from decimal import Decimal

from amber.specialists.prequal.domain.dates import LocaleHint


@dataclass(frozen=True)
class ParsedMoney:
    value: Decimal | None
    currency: str
    normalised: str
    ambiguity: bool


_CURRENCIES = {"$": "USD", "USD": "USD", "EUR": "EUR", "GBP": "GBP"}
_SCALES = {"": Decimal(1), "K": Decimal(1000), "M": Decimal(1000000)}


def parse_money(raw: str, locale_hint: LocaleHint) -> ParsedMoney:
    text = " ".join(raw.strip().upper().split())
    match = re.fullmatch(r"(?:(USD|EUR|GBP|\$)\s*)?([+-]?[0-9][0-9., ]*)\s*([KM]?)", text)
    if match is None:
        return ParsedMoney(None, "USD", text, True)
    prefix, number, scale = match.groups()
    currency = _CURRENCIES.get(prefix or "USD", "USD")
    if locale_hint == "unknown" and ("," in number or prefix is None):
        return ParsedMoney(None, currency, text, True)
    number = number.strip()
    if locale_hint == "eu":
        valid = re.fullmatch(r"[+-]?(?:\d+|\d{1,3}(?:[. ]\d{3})+)(?:,\d+)?", number)
        canonical = number.replace(".", "").replace(" ", "").replace(",", ".")
    else:
        valid = re.fullmatch(r"[+-]?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?", number)
        canonical = number.replace(",", "")
    if valid is None:
        return ParsedMoney(None, currency, text, True)
    value = Decimal(canonical) * _SCALES[scale]
    return ParsedMoney(value, currency, format(value, "f"), False)
