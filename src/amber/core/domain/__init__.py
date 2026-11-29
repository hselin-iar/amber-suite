"""Pure maths: units, dates and calendars, money, names, milestone order (DOC3-overall §3.1).

Specialists import only these public names, never the submodules.
"""

from amber.core.domain.dates import ParsedDate, WorkCalendar, parse_date
from amber.core.domain.events import EVENT_ORDER, MilestoneEvent, pair_is_ordered
from amber.core.domain.money import ParsedMoney, parse_money
from amber.core.domain.names import (
    LegalSuffixRow,
    LegalSuffixTable,
    NameMatch,
    NameParts,
    load_legal_suffixes,
    name_match,
    normalise_company_name,
    split_name,
)
from amber.core.domain.units import (
    Quantity,
    UnitMismatch,
    convert,
    normalise_unit,
    quantities_equal,
    same_dimension,
)

__all__ = [
    "EVENT_ORDER",
    "LegalSuffixRow",
    "LegalSuffixTable",
    "MilestoneEvent",
    "NameMatch",
    "NameParts",
    "ParsedDate",
    "ParsedMoney",
    "Quantity",
    "UnitMismatch",
    "WorkCalendar",
    "convert",
    "load_legal_suffixes",
    "name_match",
    "normalise_company_name",
    "normalise_unit",
    "pair_is_ordered",
    "parse_date",
    "parse_money",
    "quantities_equal",
    "same_dimension",
    "split_name",
]
