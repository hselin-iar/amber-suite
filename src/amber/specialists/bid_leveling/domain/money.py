"""Strict money parser (babel + price-parser cross-check), money detector, and quantize (X12)."""

from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, cast

from babel.numbers import NumberFormatError, parse_decimal  # pyright: ignore[reportMissingTypeStubs]
from price_parser import Price  # pyright: ignore[reportMissingTypeStubs]

from amber.specialists.bid_leveling.models import ParsedAmount

__all__ = ["money_in_text", "parse_amount", "quantize_amount"]

_CURRENCY_SYMBOLS = {
    "$": "USD",
    "US$": "USD",
    "€": "EUR",
    "£": "GBP",
    "¥": "JPY",
    "CAD": "CAD",
    "USD": "USD",
    "EUR": "EUR",
    "GBP": "GBP",
    "JPY": "JPY",
}
_MINOR_UNITS = {"JPY": 0, "KRW": 0, "KWD": 3, "BHD": 3, "OMR": 3}
_MONEY_TEXT_RE = re.compile(
    r"(?:[$€£¥]|US\$|\b(?:USD|EUR|GBP|CAD|AUD|JPY)\b)\s*\d|\b\d{1,3}(?:,\d{3})+(?:\.\d+)?\b",
    re.IGNORECASE,
)


def _strip_currency(raw: str) -> tuple[str, str | None]:
    text = raw.strip()
    detected: str | None = None
    for tok, code in sorted(_CURRENCY_SYMBOLS.items(), key=lambda x: -len(x[0])):
        if tok in text.upper():
            detected = code
            text = re.sub(re.escape(tok), "", text, flags=re.IGNORECASE).strip()
    return text, detected


def parse_amount(
    raw: str,
    *,
    locale_hint: str | None = "en_US",
    currency_hint: str = "USD",
) -> ParsedAmount | None:
    """Parse amount only when babel strict decimal and price_parser.Price agree (X12)."""
    if not raw or not raw.strip():
        return None
    stripped, detected_ccy = _strip_currency(raw)
    if not stripped:
        return None

    loc = locale_hint or "en_US"
    try:
        babel_val = Decimal(str(cast(Any, parse_decimal)(stripped, locale=loc, strict=True)))
    except (NumberFormatError, InvalidOperation, ValueError):
        return None

    pp = cast(Any, Price).fromstring(raw)
    pp_amount: Decimal | None = pp.amount
    if pp_amount is None:
        return None

    if babel_val.normalize() != pp_amount.normalize():
        return None

    return ParsedAmount(
        amount=babel_val,
        currency=detected_ccy or currency_hint,
        raw=raw,
    )


def money_in_text(text: str) -> bool:
    """Return True when text contains a currency amount or 4+ digit grouped figure (BL-22)."""
    return bool(_MONEY_TEXT_RE.search(text))


def quantize_amount(amount: Decimal, currency: str = "USD") -> Decimal:
    """Round display amount half-up to the currency minor unit."""
    places = _MINOR_UNITS.get(currency.upper(), 2)
    step = Decimal("1") if places == 0 else Decimal(f"1e-{places}")
    return amount.quantize(step, rounding=ROUND_HALF_UP)
