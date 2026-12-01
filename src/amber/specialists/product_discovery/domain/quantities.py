"""Read an observed number only when its unit is explicit."""

import re
from dataclasses import dataclass
from decimal import Decimal

from .unit_table import UnitRef, UnitTable

_NUMBER_UNIT = re.compile(r"^\s*([+-]?(?:\d+(?:\.\d+)?|\.\d+))\s*([^\s].*?)\s*$")
_ALIASES = {"kWe": "kW", "kVA": "kV.A", "MVA": "MV.A"}


@dataclass(frozen=True)
class ParsedOffered:
    value: Decimal
    unit: UnitRef
    condition_text: str | None


@dataclass(frozen=True)
class ParseError:
    field: str
    message: str


def parse_offered(
    value_string: str, condition_string: str | None, table: UnitTable
) -> ParsedOffered | ParseError:
    match = _NUMBER_UNIT.fullmatch(value_string)
    if match is None:
        return ParseError("value", "An explicit supported unit is required.")
    number, unit = match.groups()
    ref = table.get(_ALIASES.get(unit, unit))
    if ref is None:
        return ParseError("unit", "Unsupported offered unit.")
    return ParsedOffered(Decimal(number), ref, condition_string)
