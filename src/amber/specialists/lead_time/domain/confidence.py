"""Derive the evidence band independently of interval calibration."""

from dataclasses import dataclass
from typing import Literal

from amber.core.contract.tasks.lead_time import RubricInputs


@dataclass(frozen=True)
class ConfidenceCfg:
    newest_days: int
    high_min_agreeing_rows: int


def evidence_band(r: RubricInputs, cfg: ConfidenceCfg) -> Literal["low", "medium", "high"]:
    if (
        r.independent_sources < cfg.high_min_agreeing_rows
        or r.newest_evidence_age_days is None
        or r.newest_evidence_age_days > cfg.newest_days
        or r.r4_only
        or r.expert_only
        or r.extended_window_used
        or r.point_value_only
    ):
        return "low"
    if (
        r.quote_complete
        and r.agreeing_in_window_rows >= cfg.high_min_agreeing_rows
        and r.clock_stated
        and not r.caps_applied
    ):
        return "high"
    return "medium"
