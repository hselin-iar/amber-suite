"""Compare explicit data-sheet revision dates."""

from datetime import date
from typing import Literal


def age_months(revision: date, today: date) -> int:
    if revision > today:
        raise ValueError("Revision is newer than the assessment date")
    return (
        (today.year - revision.year) * 12
        + today.month
        - revision.month
        - (today.day < revision.day)
    )


def newer(a: date | None, b: date | None) -> Literal["a", "b", "tie", "unknown"]:
    if a is None or b is None:
        return "unknown"
    if a == b:
        return "tie"
    return "a" if a > b else "b"
