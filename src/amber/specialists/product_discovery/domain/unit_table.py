"""Validate and convert the configured UCUM units."""

from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import cast

import yaml
from pydantic import TypeAdapter
from ucumvert import PintUcumRegistry  # pyright: ignore[reportMissingTypeStubs]


@dataclass(frozen=True)
class UnitRef:
    ucum: str
    pint_expr: str
    kind: str


type UnitTable = dict[str, UnitRef]


@lru_cache(maxsize=1)
def registry() -> PintUcumRegistry:
    return PintUcumRegistry(non_int_type=Decimal)  # pyright: ignore[reportArgumentType]


def load(path: Path) -> UnitTable:
    values = cast(object, yaml.safe_load(path.read_bytes()))  # pyright: ignore[reportUnknownMemberType]
    rows = TypeAdapter(list[UnitRef]).validate_python(values)
    result: UnitTable = {}
    reg = registry()
    for row in rows:
        if row.ucum in result:
            raise ValueError(f"Duplicate UCUM code {row.ucum}")
        reg.from_ucum(row.ucum)  # pyright: ignore[reportUnknownMemberType]
        result[row.ucum] = row
    return result


def convert(value: Decimal, from_ucum: str, to_ucum: str) -> Decimal:
    if from_ucum == to_ucum:
        return value
    reg = registry()
    source = reg.from_ucum(from_ucum)  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    target = reg.from_ucum(to_ucum)  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    quantity = reg.Quantity(value * source.magnitude, source.units)  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType, reportUnknownVariableType]
    converted = cast(object, quantity.to(target.units).magnitude / target.magnitude)  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
    return Decimal(str(converted))
