"""`units.convert` over core's pint registry (§P.3.2); kVA -> kW without a power factor is
`Incompatible` — pure."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from amber.core.domain import UnitMismatch, normalise_unit
from amber.core.domain import convert as core_convert

__all__ = ["Converted", "Incompatible", "convert"]


@dataclass(frozen=True)
class Converted:
    value: Decimal
    unit: str


@dataclass(frozen=True)
class Incompatible:
    reason: str


def convert(value: Decimal, frm: str, to: str) -> Converted | Incompatible:
    try:
        out = core_convert(value, frm, to)
    except UnitMismatch as exc:
        return Incompatible(str(exc))
    return Converted(out, normalise_unit(to) or to)
