"""Normalize certificate dates and preserve ambiguous day/month ordering."""

import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

type LocaleHint = Literal["us", "iso", "eu", "unknown"]


@dataclass(frozen=True)
class ParsedDate:
    value: date | None
    normalised: str
    ambiguity: bool


_FORMATS = {
    "MM/DD/YYYY": "%m/%d/%Y",
    "DD/MM/YYYY": "%d/%m/%Y",
    "YYYY-MM-DD": "%Y-%m-%d",
}


def parse_date(
    raw: str,
    locale_hint: LocaleHint,
    form_labels_format: str | None,
) -> ParsedDate:
    text = " ".join(raw.strip().split())
    label_format = _FORMATS.get((form_labels_format or "").upper())
    numeric = re.fullmatch(r"(\d{1,2})[/-](\d{1,2})[/-](\d{4})", text)
    if label_format is not None:
        formats = (label_format,)
    elif numeric is not None:
        first, second = int(numeric[1]), int(numeric[2])
        if first != second and 1 <= first <= 12 and 1 <= second <= 12:
            return ParsedDate(None, text, True)
        orders = (
            ("%d/%m/%Y", "%m/%d/%Y")
            if locale_hint == "eu"
            else (
                "%m/%d/%Y",
                "%d/%m/%Y",
            )
        )
        formats = orders if "/" in text else tuple(order.replace("/", "-") for order in orders)
    else:
        formats = ("%Y-%m-%d", "%Y/%m/%d", "%B %d, %Y", "%b %d, %Y", "%d %B %Y")

    for fmt in formats:
        try:
            parsed = datetime.strptime(text, fmt).date()
        except ValueError:
            continue
        return ParsedDate(parsed, parsed.isoformat(), False)
    return ParsedDate(None, text, False)


def is_expired_on(expires_on: date, as_of: date) -> bool:
    return expires_on < as_of
