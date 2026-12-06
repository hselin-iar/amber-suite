"""SR-14 revise-and-resubmit (R&R) probability and extra-cycle duration model."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from amber.core.contract.tasks.schedule_risk import ChainStage, FinishPercentile
from amber.specialists.schedule_risk.config import rulepack_value
from amber.specialists.schedule_risk.models import (
    ComplianceView,
    ProcurementChain,
    RrAssumption,
    ScheduleModel,
)

__all__ = [
    "apply_at_percentile",
    "build_rr_assumption",
    "extra_cycle_duration",
    "rr_probability",
]


def _rr_val(cfg: Mapping[str, Any], key: str) -> Any:
    val = rulepack_value(cfg, "rr", key)
    if val is None:
        raise KeyError(f"missing rulepack key rr.{key}")
    return val


def rr_probability(view: ComplianceView | None, cfg: Mapping[str, Any]) -> RrAssumption:
    """Compute SR-14 R&R probability and basis from compliance verdict counts."""
    if view is None:
        return RrAssumption(
            probability=Decimal(str(_rr_val(cfg, "p_none"))),
            basis="no_compliance_result",
            extra_cycle_calendar_days=None,
            extra_cycle_working_days=None,
            applied_at=frozenset(),
            config_keys=("rr.p_none",),
        )

    dev_undisclosed = view.by_verdict.get("deviation_undisclosed", 0)
    missing_ev = view.by_verdict.get("missing_evidence", 0)
    conflict_ev = view.by_verdict.get("conflicting_evidence", 0)

    if view.open_blocking >= 1 or dev_undisclosed >= 1 or missing_ev >= 1:
        return RrAssumption(
            probability=Decimal(str(_rr_val(cfg, "p_blocking"))),
            basis="blocking_or_missing",
            extra_cycle_calendar_days=None,
            extra_cycle_working_days=None,
            applied_at=frozenset(),
            config_keys=("rr.p_blocking",),
        )
    if view.open_review >= 1 or conflict_ev >= 1:
        return RrAssumption(
            probability=Decimal(str(_rr_val(cfg, "p_open_review"))),
            basis="open_review",
            extra_cycle_calendar_days=None,
            extra_cycle_working_days=None,
            applied_at=frozenset(),
            config_keys=("rr.p_open_review",),
        )
    return RrAssumption(
        probability=Decimal(str(_rr_val(cfg, "p_clean"))),
        basis="clean_review",
        extra_cycle_calendar_days=None,
        extra_cycle_working_days=None,
        applied_at=frozenset(),
        config_keys=("rr.p_clean",),
    )


def apply_at_percentile(
    rr: RrAssumption,
    percentile: FinishPercentile,
    cfg: Mapping[str, Any],
) -> bool:
    """Bernoulli quantile rule: apply extra cycle iff P(R&R) > cutoff for percentile."""
    if percentile == "p50":
        cutoff = Decimal(str(_rr_val(cfg, "apply_p50_above")))
        return rr.probability > cutoff
    cutoff = Decimal(str(_rr_val(cfg, "apply_p80_above")))
    return rr.probability > cutoff


def extra_cycle_duration(
    model: ScheduleModel,
    chain: ProcurementChain,
    cfg: Mapping[str, Any],
) -> tuple[int | None, Decimal | None]:
    """Return (extra_cycle_calendar_days, extra_cycle_working_days) per UFGS/Alves SR-14."""
    rev_ref = next(
        (
            row.activity_ref
            for row in chain.stages
            if row.stage == ChainStage.SUBMITTAL_REVIEW and row.activity_ref
        ),
        None,
    )
    if rev_ref is not None and rev_ref in model.activities:
        rev_wd = model.activities[rev_ref].original_duration_wd
        prep_wd = Decimal(str(_rr_val(cfg, "resubmittal_prep_wd")))
        return None, rev_wd + prep_wd
    extra_cd = int(_rr_val(cfg, "extra_cycle_cd"))
    return extra_cd, None


def build_rr_assumption(
    model: ScheduleModel,
    chain: ProcurementChain,
    view: ComplianceView | None,
    cfg: Mapping[str, Any],
) -> RrAssumption:
    """Build complete RrAssumption including extra cycle duration and applied percentiles."""
    base = rr_probability(view, cfg)
    extra_cd, extra_wd = extra_cycle_duration(model, chain, cfg)
    applied: set[FinishPercentile] = set()
    if apply_at_percentile(base, "p50", cfg):
        applied.add("p50")
    if apply_at_percentile(base, "p80", cfg):
        applied.add("p80")
    dur_key = "rr.resubmittal_prep_wd" if extra_wd is not None else "rr.extra_cycle_cd"
    return RrAssumption(
        probability=base.probability,
        basis=base.basis,
        extra_cycle_calendar_days=extra_cd,
        extra_cycle_working_days=extra_wd,
        applied_at=frozenset(applied),
        config_keys=(
            *base.config_keys,
            dur_key,
            "rr.apply_p50_above",
            "rr.apply_p80_above",
        ),
    )
