"""Parse stated evidence dates without using the system clock or locale."""

import re
from calendar import monthrange
from dataclasses import dataclass
from datetime import date
from typing import Literal

_MONTHS = {
    name: month
    for month, name in enumerate(
        [
            "january",
            "february",
            "march",
            "april",
            "may",
            "june",
            "july",
            "august",
            "september",
            "october",
            "november",
            "december",
        ],
        1,
    )
}
_MONTHS.update({name[:3]: month for name, month in tuple(_MONTHS.items())})


class AsOfMissing(ValueError):
    """The evidence has neither a stated period nor a publication date."""


@dataclass(frozen=True)
class AsOfRange:
    start: date
    end: date
    basis: Literal["stated", "publish_date"]


def _months(year: int, first: int, last: int) -> AsOfRange:
    return AsOfRange(date(year, first, 1), date(year, last, monthrange(year, last)[1]), "stated")


def _stated_period(text: str) -> AsOfRange | None:
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
        day = date.fromisoformat(text)
        return AsOfRange(day, day, "stated")
    if quarter := re.fullmatch(r"q([1-4])\s+([0-9]{4})", text):
        first = 3 * (int(quarter[1]) - 1) + 1
        return _months(int(quarter[2]), first, first + 2)
    if compact := re.fullmatch(r"([1-4])q([0-9]{2})", text):
        first = 3 * (int(compact[1]) - 1) + 1
        return _months(2000 + int(compact[2]), first, first + 2)
    if half := re.fullmatch(r"h([12])\s+([0-9]{4})", text):
        first = 6 * (int(half[1]) - 1) + 1
        return _months(int(half[2]), first, first + 5)
    named = re.fullmatch(r"([a-z]+)\s+([0-9]{4})", text)
    if named and (month := _MONTHS.get(named[1])) is not None:
        return _months(int(named[2]), month, month)
    if year := re.fullmatch(r"(?:mid-)?([0-9]{4})", text):
        return _months(int(year[1]), 1, 12)
    return None


def parse_as_of(text: str | None, publish_date: date | None) -> AsOfRange:
    if text:
        phrase = " ".join(text.casefold().split()).removeprefix("as of ")
        try:
            stated = _stated_period(phrase)
        except ValueError:
            stated = None
        if stated is not None:
            return stated
    if publish_date is None:
        raise AsOfMissing("Evidence needs a stated period or publication date")
    return AsOfRange(publish_date, publish_date, "publish_date")
