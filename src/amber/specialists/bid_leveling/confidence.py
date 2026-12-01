"""Code-derived Confidence builder (never from model text; DOC3 §P.3.9)."""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from amber.core.contract import Confidence

__all__ = ["confidence_for"]

_BAND_ORDER: dict[Literal["low", "medium", "high"], int] = {"low": 0, "medium": 1, "high": 2}
_ORDER_TO_BAND: dict[int, Literal["low", "medium", "high"]] = {0: "low", 1: "medium", 2: "high"}


_KIND_BY_TYPE: dict[str, Literal["extraction", "match", "judgment"]] = {
    "line_mapping": "match",
    "baseline_conflict": "judgment",
    "exclusion": "judgment",
    "qualification": "judgment",
    "possible_material_deviation": "judgment",
    "ordering_statement": "judgment",
    "clarification_draft": "judgment",
}


def confidence_for(
    finding_type: str,
    *,
    gates_pass: bool,
    agreement_ratio: Decimal,
    repaired: bool,
    ocr_low: bool,
    weak_input_band: Literal["low", "medium", "high"] = "high",
    checker_v5_pass: bool = True,
) -> Confidence:
    """Compute uncalibrated Confidence strictly from gates, agreement, verifier, and input band."""
    if not gates_pass or ocr_low or agreement_ratio < Decimal("0.6667") or not checker_v5_pass:
        band: Literal["low", "medium", "high"] = "low"
    elif repaired or agreement_ratio < Decimal("1.0"):
        band = "medium"
    else:
        band = "high"

    min_rank = min(_BAND_ORDER[band], _BAND_ORDER[weak_input_band])
    final_band = _ORDER_TO_BAND[min_rank]
    code_computed = finding_type in (
        "leveled_range",
        "arithmetic_conflict",
        "price_screen",
        "validity_countdown",
        "ordering_statement",
        "adjustment",
        "commercial_risk",
    )
    return Confidence(
        band=final_band,
        kind=_KIND_BY_TYPE.get(finding_type, "extraction"),
        calibration="uncalibrated",
        method="code" if code_computed else "gates+agreement3",
    )
