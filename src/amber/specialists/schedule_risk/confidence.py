"""Code-side confidence computation for schedule delivery risk (DOC3 §P.3.7)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any, Literal

from amber.core.contract.finding import Confidence, Interval

__all__ = ["CONFIDENCE_ORDER", "confidence_for", "min_band"]

Band = Literal["low", "medium", "high"]

CONFIDENCE_ORDER: tuple[Band, ...] = ("low", "medium", "high")
_RANK: dict[Band, int] = {"low": 0, "medium": 1, "high": 2}


def min_band(*bands: Band | str | None) -> Band:
    """Return the lowest confidence band across all non-None inputs."""
    valid: list[Band] = []
    for band in bands:
        if band in _RANK:
            valid.append(band)  # type: ignore[arg-type]
    if not valid:
        return "medium"
    return min(valid, key=_RANK.__getitem__)


def _interval_from_days(
    *,
    p10_days: int | None,
    p50_days: int | None,
    p80_days: int | None,
    method: str,
) -> Interval | None:
    if p50_days is None or p80_days is None:
        return None
    return Interval(
        p10=Decimal(p10_days) if p10_days is not None else None,
        p50=Decimal(p50_days),
        p80=Decimal(p80_days),
        unit="days",
        level=Decimal("0.70") if p10_days is not None else Decimal("0.30"),
        method=method,
        calibrated=False,
        calibration_reason="prediction_not_commitment",
    )


def _interval_from_dates(
    *,
    p50_date: date | None,
    p80_date: date | None,
    data_date: date | None,
    method: str,
) -> Interval | None:
    if p50_date is None or p80_date is None or data_date is None:
        return None
    return Interval(
        p10=None,
        p50=Decimal((p50_date - data_date).days),
        p80=Decimal((p80_date - data_date).days),
        unit="days",
        level=Decimal("0.30"),
        method=method,
        calibrated=False,
        calibration_reason="uncalibrated_monte_carlo_rank",
    )


def confidence_for(finding_type: str, inputs: dict[str, Any]) -> Confidence:
    """Compute Confidence and optional Interval strictly in code (§P.3.7)."""
    input_bands: list[Band | str | None] = list(inputs.get("input_bands") or ())
    method = str(inputs.get("method") or f"sr_code_{finding_type}")
    cap: Band = "high"

    if bool(inputs.get("shape_sensitive")) or bool(inputs.get("unverified_assumption")):
        cap = min_band(cap, "low")
    if (
        bool(inputs.get("sr16_cap"))
        or bool(inputs.get("percent_lag"))
        or bool(inputs.get("weak_link"))
        or bool(inputs.get("single_bar"))
    ):
        cap = min_band(cap, "medium")

    if finding_type in (
        "schedule_read",
        "schedule_health",
        "dcma_check",
        "procurement_check",
        "cpm_cross_check",
        "logic_cycle",
        "need_by_date",
        "slack_range",
        "finish_effect",
        "stale_input",
        "date_conflict",
        "document_text_instruction",
    ):
        base: Band = "high" if not input_bands else min_band(*input_bands)
        if inputs.get("reader_agreement") is False:
            base = min_band(base, "medium")
        return Confidence(
            band=min_band(base, cap),
            kind="extraction",
            calibration="uncalibrated",
            method=method,
        )

    if finding_type in ("item_link", "item_unlinked"):
        basis = str(inputs.get("link_basis") or "")
        link_status = str(inputs.get("link_status") or "")
        if finding_type == "item_unlinked":
            band: Band = "medium"
        elif link_status in ("confirmed_by_caller", "confirmed_by_human") or basis in (
            "activity_code_match",
            "spec_section_match",
            "submittal_register_ref",
        ):
            band = "high"
        elif basis in ("wbs_and_name", "activity_note_ref", "logic_neighbour"):
            band = "medium"
        else:
            band = "low"
        return Confidence(
            band=min_band(band, cap),
            kind="match",
            calibration="uncalibrated",
            method=method,
        )

    if finding_type == "forecast_available":
        base_band = min_band(*input_bands, cap) if input_bands else min_band("medium", cap)
        interval = _interval_from_days(
            p10_days=inputs.get("p10_days"),
            p50_days=inputs.get("p50_days"),
            p80_days=inputs.get("p80_days"),
            method=method,
        )
        return Confidence(
            band=base_band,
            kind="judgment",
            calibration="uncalibrated",
            method=method,
            interval=interval,
        )

    if finding_type == "risk_analysis":
        interval = _interval_from_dates(
            p50_date=inputs.get("finish_p50_date"),
            p80_date=inputs.get("finish_p80_date"),
            data_date=inputs.get("data_date"),
            method=method,
        )
        band = "low" if inputs.get("shape_sensitive") else min_band(*input_bands, "medium", cap)
        return Confidence(
            band=band,
            kind="judgment",
            calibration="uncalibrated",
            method=method,
            interval=interval,
        )

    kind: Literal["extraction", "match", "judgment"] = (
        "judgment"
        if finding_type
        in ("procurement_chain", "delivery_risk_class", "scenario_result", "mitigation_option")
        else "extraction"
    )
    resolved_band = min_band(*input_bands, cap) if input_bands else min_band("medium", cap)
    return Confidence(
        band=resolved_band,
        kind=kind,
        calibration="uncalibrated",
        method=method,
    )
