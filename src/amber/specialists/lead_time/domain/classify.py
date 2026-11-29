"""Classify equipment against the sourced size-band table."""

import re
from dataclasses import dataclass
from decimal import Decimal

from amber.core.contract import EquipmentClass
from amber.core.contract.tasks.lead_time import (
    SUBCLASS_TO_COARSE,
    Construction,
    EquipmentSubclass,
    Origin,
    Rating,
    RatingUnit,
    Testing,
)
from amber.specialists.lead_time.config import SizeBandTable

_KILO_TO_MEGA = {("kW", "MW"), ("kVA", "MVA")}


@dataclass(frozen=True)
class SizeBandResult:
    band: str | None
    above_top: bool
    needs_rating: bool
    reason: str


def is_consistent(coarse: EquipmentClass, sub: EquipmentSubclass) -> bool:
    return SUBCLASS_TO_COARSE[sub] == coarse


def _convert(rating: Rating, unit: RatingUnit | None) -> Decimal | None:
    if rating.unit == unit:
        return rating.value
    if (rating.unit, unit) in _KILO_TO_MEGA:
        return rating.value / 1000
    if (unit, rating.unit) in _KILO_TO_MEGA:
        return rating.value * 1000
    return None


def size_band(
    sub: EquipmentSubclass,
    rating: Rating | None,
    voltage_kv: Decimal | None,
    bands: SizeBandTable,
) -> SizeBandResult:
    spec = bands.get(sub)
    if spec is None or not spec.bands:
        return SizeBandResult("single", False, False, "")
    value = voltage_kv if spec.voltage else _convert(rating, spec.unit) if rating else None
    if value is None:
        return SizeBandResult(None, False, True, "rating or voltage in the table unit is required")
    for band in spec.bands:
        lower = Decimal(str(band.lower)) if band.lower is not None else None
        upper = Decimal(str(band.upper)) if band.upper is not None else None
        if lower is not None and value < lower:
            continue
        if upper is not None and (value > upper or (value == upper and not band.upper_inclusive)):
            continue
        return SizeBandResult(
            band.label, band.label.startswith(">") and not band.label.startswith(">="), False, ""
        )
    last = spec.bands[-1]
    if last.upper is not None and value > Decimal(str(last.upper)):
        return SizeBandResult(last.label, True, False, "rating exceeds the top published band")
    return SizeBandResult(None, False, True, "rating is outside the published bands")


def build_class_key(
    sub: EquipmentSubclass,
    band: str,
    construction: Construction,
    origin: Origin,
    testing: Testing,
) -> str:
    effective = "standard" if construction == "unknown" else construction
    return f"{sub}|{band}|{effective}|{origin}|{testing}"


def normalize_spec_section(s: str) -> str:
    digits = re.sub(r"[\s.\-]", "", s)
    if not re.fullmatch(r"[0-9]{6}", digits):
        raise ValueError("spec_section must contain six digits")
    return digits


def to_printed_csi(six: str) -> str:
    digits = normalize_spec_section(six)
    return " ".join(digits[i : i + 2] for i in range(0, 6, 2))
