"""`normalise(kind, value)` for the registry compare (§P.3.2). Never converts calendars — pure."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

__all__ = ["Normalised", "normalise"]


@dataclass(frozen=True)
class Normalised:
    ok: bool
    value: Any = None
    reason: str = ""


def _scalar(value: Any) -> bool:
    return isinstance(value, str | int | float | Decimal | date | bool)


def normalise(kind: str, value: Any) -> Normalised:
    """`iso_date`, `enum`, `id`, `days`, `name`, `compat`; a non-scalar is not normalisable."""
    if value is None or not _scalar(value):
        return Normalised(False, reason="non_scalar")
    if kind == "iso_date":
        if isinstance(value, datetime):
            return Normalised(True, value.date())
        if isinstance(value, date):
            return Normalised(True, value)
        try:
            return Normalised(True, date.fromisoformat(str(value).strip()))
        except ValueError:
            return Normalised(False, reason="not_iso_date")
    if kind == "days":
        if isinstance(value, bool):
            return Normalised(False, reason="not_a_number")
        try:
            return Normalised(True, Decimal(str(value)))
        except InvalidOperation:
            return Normalised(False, reason="not_a_number")
    if kind in ("enum", "id", "compat"):
        return Normalised(True, str(value).strip())
    if kind == "name":
        return Normalised(True, str(value))
    return Normalised(False, reason=f"no_normaliser:{kind}")
