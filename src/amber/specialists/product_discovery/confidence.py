"""Derive confidence from verified source and checker outcomes."""

from decimal import Decimal
from typing import Literal

from amber.core.contract import Confidence


def confidence_for(
    kind: Literal["extraction", "match", "judgment"],
    method: str,
    route: str | None,
    agreement: Decimal | None,
    checker: Literal["supported", "unsupported", "skipped"] | None,
    *,
    verified: bool = False,
) -> Confidence:
    band: Literal["low", "medium", "high"] = "low"
    if kind == "extraction":
        if verified and route in ("text", "table") and agreement in (None, Decimal(1)):
            band = "high"
        elif route == "ocr":
            band = "medium"
    elif kind == "match":
        if verified and route in ("maker", "registry", "user_document"):
            band = "high"
    elif checker == "supported" and agreement is not None:
        band = "high" if agreement == 1 else "medium"
    return Confidence(kind=kind, band=band, calibration="uncalibrated", method=method)
