"""SR-15 Monte Carlo Schedule Risk Analysis rule outcome (DOC3 §P.3.6)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from amber.specialists.schedule_risk.config import rulepack_value
from amber.specialists.schedule_risk.ids import SR_15
from amber.specialists.schedule_risk.models import CheckRecord, RiskSummary, RuleOutcome

__all__ = ["check_sr_15"]


def check_sr_15(summary: RiskSummary, cfg: Mapping[str, Any]) -> RuleOutcome:
    """Emit SR-15 check and shape-sensitivity band cap when triangular delta exceeds threshold."""
    limit = int(rulepack_value(cfg, "sra", "shape_sensitive_wd", default=5))

    sensitive = summary.sensitivity_delta_p80_wd > limit
    msg = f"SR-15 Monte Carlo ({summary.iterations} iter, seed={summary.seed}) " + (
        "shape_sensitive" if sensitive else "within_shape_tolerance"
    )
    meta: dict[str, Any] = {
        "shape_sensitive": sensitive,
        "sensitivity_delta_p80_wd": summary.sensitivity_delta_p80_wd,
        "iterations": summary.iterations,
        "seed": summary.seed,
        "computation_id": summary.computation_id,
    }
    if sensitive:
        meta["band_cap"] = "low"
    return RuleOutcome(
        rule_id=SR_15,
        checks=(CheckRecord(SR_15, "pass", summary.computation_id, msg),),
        metadata=meta,
    )
