"""Compute one product comparison cell from verified values."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from pint.errors import PintError

from amber.core.contract.tasks.product_discovery import (
    EVIDENCE_LEVEL_RANK,
    CellStatus,
    EvidenceLevel,
    Operator,
    PdCondition,
    RequirementClass,
    RequirementKind,
)

from .conditions import compare
from .normalize import normalize_text
from .unit_table import convert

type Spec = Decimal | str | tuple[Decimal, Decimal] | tuple[str, ...] | None


@dataclass(frozen=True)
class Requirement:
    requirement_id: str
    operator: Operator
    value: Spec
    unit: str | None
    unit_kind: str | None
    condition: PdCondition = field(default_factory=PdCondition)
    kind: RequirementKind = "numeric"
    requirement_class: RequirementClass = "REQUIRED"
    must_match: bool = False
    applies_to: tuple[str, ...] = ()


@dataclass(frozen=True)
class Offer:
    value: Decimal | str
    unit: str | None
    unit_kind: str | None
    level: EvidenceLevel
    verified: bool = False
    condition: PdCondition = field(default_factory=PdCondition)
    quarantined: bool = False
    cited_pf: Decimal | None = None


@dataclass(frozen=True)
class CellResult:
    status: CellStatus
    spec_value: Spec
    offered_value: Decimal | str | None = None
    evidence_level: EvidenceLevel | None = None
    delta_pct: Decimal | None = None
    comparison_rule_id: str | None = None
    reason_codes: tuple[str, ...] = ()


def _comparable_value(requirement: Requirement, offer: Offer) -> Decimal | str | None:
    if isinstance(offer.value, str):
        return offer.value if requirement.unit is None and offer.unit is None else None
    if requirement.unit is None or offer.unit is None:
        return offer.value if requirement.unit == offer.unit else None
    try:
        if requirement.unit_kind == offer.unit_kind:
            return convert(offer.value, offer.unit, requirement.unit)
        if (
            requirement.unit_kind == "real_power"
            and offer.unit_kind == "apparent_power"
            and offer.cited_pf is not None
            and 0 < offer.cited_pf <= 1
        ):
            compatible_units = {"V.A": "W", "kV.A": "kW", "MV.A": "MW"}
            if offer.unit in compatible_units:
                return convert(
                    offer.value * offer.cited_pf, compatible_units[offer.unit], requirement.unit
                )
    except (PintError, ValueError):
        return None
    return None


def _agree(a: Decimal | str, b: Decimal | str) -> bool:
    if isinstance(a, Decimal) and isinstance(b, Decimal):
        return abs(a - b) <= max(abs(a), abs(b)) * Decimal("1e-9")
    return isinstance(a, str) and isinstance(b, str) and normalize_text(a) == normalize_text(b)


def _bounds(op: Operator, spec: Spec, value: Decimal | str) -> tuple[bool, Decimal | None]:
    if op == "present":
        return True, None
    if isinstance(value, str):
        if op == "=" and isinstance(spec, str):
            return normalize_text(value) == normalize_text(spec), None
        if op == "in" and isinstance(spec, tuple):
            return any(
                isinstance(item, str) and normalize_text(item) == normalize_text(value)
                for item in spec
            ), None
        return False, None
    if op == "range" and isinstance(spec, tuple) and len(spec) == 2:
        low, high = spec
        if isinstance(low, Decimal) and isinstance(high, Decimal):
            return low <= value <= high, low if value < low else high
    if not isinstance(spec, Decimal):
        return False, None
    if op == ">=":
        return value >= spec, spec
    if op == ">":
        return value > spec, spec
    if op == "<=":
        return value <= spec, spec
    if op == "<":
        return value < spec, spec
    if op == "=":
        exponent = max(int(value.as_tuple().exponent), int(spec.as_tuple().exponent))
        quantum = Decimal(1).scaleb(exponent)
        return value.quantize(quantum) == spec.quantize(quantum), spec
    return False, None


def compute_cell(
    req: Requirement,
    offers: Sequence[Offer],
    *,
    near_miss_pct: Decimal | None,
    item_id: str | None = None,
) -> CellResult:
    if req.applies_to and item_id is not None and item_id not in req.applies_to:
        return CellResult("NOT_APPLICABLE", req.value)
    verified = [offer for offer in offers if offer.verified and not offer.quarantined]
    if not verified:
        return CellResult("UNKNOWN", req.value, reason_codes=("no_value",))
    comparable: list[tuple[Decimal | str, Offer]] = []
    condition_unstated = False
    for offer in verified:
        value = _comparable_value(req, offer)
        if value is None:
            continue
        condition = compare(req.condition, offer.condition)
        if condition.verdict == "UNSTATED":
            condition_unstated = True
        elif condition.verdict == "MATCH":
            comparable.append((value, offer))
    if not comparable:
        if condition_unstated:
            return CellResult("UNKNOWN", req.value, reason_codes=("condition_unstated",))
        return CellResult("CONFLICT_CONDITION", req.value)
    if any(not _agree(comparable[0][0], value) for value, _ in comparable[1:]):
        return CellResult("CONFLICT_VALUE", req.value, comparison_rule_id="A1-H5")
    value, best = max(comparable, key=lambda item: EVIDENCE_LEVEL_RANK[item[1].level])
    if (
        best.level == "CLAIM_ONLY"
        or (req.kind == "certification" and best.level != "CERTIFICATE")
        or (
            best.level == "DISTRIBUTOR"
            and (req.requirement_class == "REQUIRED" or req.operator == "present")
        )
    ):
        reasons = ("distributor_cap",) if best.level == "DISTRIBUTOR" else ()
        return CellResult("CLAIMED_ONLY", req.value, value, best.level, reason_codes=reasons)
    operator = "=" if req.kind == "certification" and isinstance(req.value, str) else req.operator
    meets, bound = _bounds(operator, req.value, value)
    delta = (value - bound) / bound * 100 if isinstance(value, Decimal) and bound else None
    if meets:
        status: CellStatus = "MET_BY_EVIDENCE"
    elif (
        delta is not None
        and delta != 0
        and near_miss_pct is not None
        and abs(delta) <= near_miss_pct
    ):
        status = "NEAR_MISS"
    else:
        status = "NOT_MET"
    return CellResult(status, req.value, value, best.level, delta)
