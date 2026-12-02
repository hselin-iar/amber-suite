"""Heterogeneity label and band cap (§P.3.2, RC-10) — pure."""

from __future__ import annotations

from typing import Literal

from amber.core.contract.tasks.reviewer import Heterogeneity

__all__ = ["Band", "band_cap", "label"]

Band = Literal["low", "medium", "high"]


def label(
    producer_family: str | None,
    producer_id: str | None,
    reviewer_family: str | None,
    reviewer_model_id: str | None,
) -> Heterogeneity:
    """Unknown producer or reviewer family -> `same_model` (conservative, E4)."""
    if not producer_family or not reviewer_family or not producer_id or not reviewer_model_id:
        return "same_model"
    if producer_family != reviewer_family:
        return "different_family"
    if producer_id != reviewer_model_id:
        return "different_model_same_family"
    return "same_model"


def band_cap(h: Heterogeneity, *, cap_band: Band) -> Band:
    """`cap_band` is the rule pack's `heterogeneity.cap_band` (RC-10) for a same-family reviewer."""
    return "high" if h == "different_family" else cap_band
