"""Adapt the allowlisted fields of a compliance requirement finding."""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Literal, cast

from pydantic import ValidationError

from amber.core.contract.tasks.product_discovery import (
    Operator,
    PdCondition,
    RequirementClass,
    RequirementKind,
)

from .cells import Requirement, Spec
from .unit_table import UnitTable, convert

_OPERATORS: dict[str, Operator] = {
    "ge": ">=",
    "gt": ">",
    "le": "<=",
    "lt": "<",
    "eq": "=",
    "range": "range",
    "in_set": "in",
    "has_feature": "present",
    "listed_to": "present",
    "dimension_max": "<=",
}
_CLASSES: dict[str, RequirementClass] = {
    "required": "REQUIRED",
    "preferred": "PREFERRED",
    "informational": "INFORMATIONAL",
}
_UNIT_ALIASES = {
    "kVA": "kV.A",
    "MVA": "MV.A",
    "in": "[in_i]",
    "ft": "[ft_i]",
    "lb": "[lb_av]",
    "dB(A)": "dB{A}",
}


@dataclass(frozen=True)
class Unmapped:
    requirement_id: str
    reason: Literal["operator_unmapped", "judgment_text", "unit_unmapped"]


def _typed_value(raw: object, operator: Operator, numeric: bool) -> Spec:
    if operator == "present":
        return raw if isinstance(raw, str) else None
    if isinstance(raw, (list, tuple)):
        items = cast(list[object] | tuple[object, ...], raw)
        if operator == "range" and len(items) == 2:
            return Decimal(str(items[0])), Decimal(str(items[1]))
        if operator == "in" and all(isinstance(item, str) for item in items):
            return tuple(str(item) for item in items)
        raise ValueError("Requirement operator expects a different value shape")
    if numeric:
        return Decimal(str(raw))
    if isinstance(raw, str):
        return raw
    raise ValueError("Requirement has no comparable value")


def from_compliance(
    record: Mapping[str, object], table: UnitTable
) -> Requirement | Unmapped | None:
    if record["status"] != "active":
        return None
    requirement_id = str(record["requirement_id"])
    source_operator = str(record["operator"])
    operator = _OPERATORS.get(source_operator)
    if operator is None:
        return Unmapped(
            requirement_id,
            "judgment_text" if source_operator == "text_judgment" else "operator_unmapped",
        )
    unit = str(record["unit"]) if record.get("unit") is not None else None
    if unit is not None:
        unit = _UNIT_ALIASES.get(unit, unit)
        if unit not in table:
            return Unmapped(requirement_id, "unit_unmapped")
    numeric = unit is not None or operator in {">", ">=", "<", "<=", "range"}
    source_condition = record.get("condition")
    if not isinstance(source_condition, Mapping):
        source_condition = {}
    condition_values: dict[str, object] = {}
    for source_key, value in cast(Mapping[str, object], source_condition).items():
        key = {"power_factor": "pf", "voltage_v": "system_voltage_v"}.get(
            str(source_key), str(source_key)
        )
        condition_values[key] = value
    try:
        value = _typed_value(record.get("value"), operator, numeric)
        condition = PdCondition.model_validate(condition_values)
        if source_operator == "dimension_max":
            if unit is None or table[unit].kind != "length" or not isinstance(value, Decimal):
                return Unmapped(requirement_id, "unit_unmapped")
            value, unit = convert(value, unit, "mm"), "mm"
    except (ValueError, InvalidOperation, ValidationError):
        return Unmapped(requirement_id, "operator_unmapped")
    kind: RequirementKind = "numeric" if numeric else "enum"
    if source_operator == "listed_to":
        kind = "certification"
    elif operator == "present":
        kind = "presence"
    requirement_class = _CLASSES[str(record["obligation"])]
    applies_to = record.get("applies_to")
    return Requirement(
        requirement_id,
        operator,
        value,
        unit,
        table[unit].kind if unit is not None else None,
        condition=condition,
        kind=kind,
        requirement_class=requirement_class,
        must_match=requirement_class == "REQUIRED" and record.get("must_check") is True,
        applies_to=tuple(str(item) for item in cast(list[object] | tuple[object, ...], applies_to))
        if isinstance(applies_to, (list, tuple))
        else (),
    )
