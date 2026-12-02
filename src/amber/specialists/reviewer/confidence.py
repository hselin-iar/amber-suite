"""`confidence_for` (§P.3.9): from the lane, trials, heterogeneity and checker; never from model
text, and the model lane never reaches `high`. The checker's raw score is not an input."""

from __future__ import annotations

from typing import Literal

from amber.core.contract.finding import Confidence
from amber.core.contract.tasks.reviewer import CheckerLabel, Heterogeneity, Lane
from amber.specialists.reviewer.domain.heterogeneity import Band
from amber.specialists.reviewer.rules.heterogeneity import apply as apply_cap

__all__ = ["confidence_for"]


def confidence_for(
    lane: Lane,
    *,
    rule_id: str | None = None,
    match: bool = False,
    trials: int = 0,
    trials_agree: bool = False,
    heterogeneity: Heterogeneity | None = None,
    checker_label: CheckerLabel | None = None,
    inconclusive_reason: str | None = None,
    cap_band: Band | None = None,
) -> Confidence:
    """`cap_band`: the rule pack's `heterogeneity.cap_band`, required on the model lane."""
    if inconclusive_reason is not None and lane == "model":
        return _c("low", "judgment", f"inconclusive:{inconclusive_reason}")
    if lane == "code":
        if rule_id is None:
            raise ValueError("a code-lane confidence names its rule")
        return _c("high", "match" if match else "extraction", f"code_rule:{rule_id}")
    if cap_band is None:
        raise ValueError("a model-lane confidence needs the rule pack's heterogeneity.cap_band")
    if trials >= 2 and trials_agree:
        method = "rubric+2_trials_agree"
        if checker_label == "supported":
            method += "+checker_agrees"
        band: Literal["low", "medium", "high"] = "medium"
    else:
        method, band = "rubric+1_trial", "low"
    if heterogeneity is None or heterogeneity != "different_family":
        method += "+same_family_cap"
        band = apply_cap(band, heterogeneity or "same_model", cap_band=cap_band)
    return _c(band, "judgment", method)


def _c(
    band: Literal["low", "medium", "high"],
    kind: Literal["extraction", "match", "judgment"],
    method: str,
) -> Confidence:
    return Confidence(band=band, kind=kind, calibration="uncalibrated", method=method)
