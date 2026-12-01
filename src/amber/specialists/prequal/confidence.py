"""Confidence for verified extraction, registry matching, and checked judgments."""

from collections.abc import Sequence
from decimal import Decimal
from typing import Literal, cast

from amber.core.contract import Confidence

type Kind = Literal["extraction", "match", "judgment"]
type Route = Literal["acroform", "text", "table", "ocr", "vlm", "registry", "computed"]
type Band = Literal["low", "medium", "high"]


def confidence_for(
    kind: Kind,
    method: str,
    route: Route | None,
    agreement: Decimal | None,
    checker: Literal["supported", "unsupported", "skipped"] | None,
    match_score: Decimal | None = None,
    *,
    name_strong: Decimal | None = None,
    identifier_agreement: bool = False,
    verified: bool = False,
) -> Confidence:
    band: Band = "low"
    if kind == "match":
        if identifier_agreement:
            band = "high"
        elif match_score is not None and name_strong is not None and match_score >= name_strong:
            band = "medium"
    elif kind == "judgment" and checker == "supported" and agreement is not None:
        band = "high" if agreement == 1 else "medium"
    elif kind == "extraction":
        if verified and route in {"acroform", "text", "table", "computed", "registry"}:
            band = "high"
        elif route == "ocr":
            band = "medium"
    return Confidence(band=band, kind=kind, method=method, calibration="uncalibrated")


def minimum_band(inputs: Sequence[Confidence]) -> Band:
    bands: tuple[Band, ...] = ("low", "medium", "high")
    return cast(Band, min((item.band for item in inputs), default="low", key=bands.index))
