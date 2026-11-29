"""Compare conditional forecast dates against the required arrival date."""

from datetime import date
from typing import Literal


def needby_check(
    date_p50: date | None,
    date_p80: date | None,
    needed_by: date | None,
) -> Literal["none", "p80_only", "p50_and_p80"] | None:
    if date_p50 is None or date_p80 is None or needed_by is None:
        return None
    if date_p50 > needed_by:
        return "p50_and_p80"
    if date_p80 > needed_by:
        return "p80_only"
    return "none"
