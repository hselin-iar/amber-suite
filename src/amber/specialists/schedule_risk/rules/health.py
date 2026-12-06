"""Schedule health rules SR-4, SR-11 (cross-check), and SR-12 (cycles) (DOC3 §P.3.6)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from amber.core.contract.tasks.schedule_risk import HARD_CONSTRAINTS, HealthStatus
from amber.specialists.schedule_risk.config import DcmaCatalogConfig, rulepack_value
from amber.specialists.schedule_risk.domain.calendars import workdays_between
from amber.specialists.schedule_risk.domain.graph import find_cycles
from amber.specialists.schedule_risk.domain.metrics import compute_dcma_metrics
from amber.specialists.schedule_risk.ids import SR_4, SR_11, SR_12, cycle_key
from amber.specialists.schedule_risk.models import (
    CheckRecord,
    CpmResult,
    HealthResult,
    MetricResult,
    RuleOutcome,
    ScheduleModel,
)
from amber.specialists.schedule_risk.rules.dcma import evaluate_all_dcma

__all__ = ["check_sr_4", "check_sr_11", "check_sr_12", "evaluate_schedule_health"]


def _rp_val(rulepack: Mapping[str, Any], key: str, default: Any) -> Any:
    return rulepack_value(rulepack, key, default=default)


def check_sr_12(model: ScheduleModel) -> RuleOutcome:
    """Detect logic cycles -> health unusable + SCHEDULE_FIX_REQUIRED open item."""
    cycles = find_cycles(model.relationships)
    if not cycles:
        return RuleOutcome(
            rule_id=SR_12,
            checks=(CheckRecord(SR_12, "pass", None, "Schedule network is acyclic"),),
        )
    findings = tuple(
        (
            "logic_cycle",
            {
                "cycle_activity_refs": list(cyc),
                "cycle_key": cycle_key(cyc),
            },
        )
        for cyc in cycles
    )
    open_items = (
        {
            "reason_code": "SCHEDULE_FIX_REQUIRED",
            "needed": "cycle_resolution",
            "from_role": "scheduler",
            "question": f"Resolve logic cycle(s) involving {', '.join(cycles[0][:5])}.",
            "answer_schema": {"cycle_key": "string"},
            "blocking": True,
            "owner_role": "scheduler",
        },
    )
    return RuleOutcome(
        rule_id=SR_12,
        checks=(CheckRecord(SR_12, "fail", cycle_key(cycles[0]), "Logic cycles detected"),),
        findings=findings,
        open_items=open_items,
        metadata={"cycles": cycles},
    )


def check_sr_11(
    model: ScheduleModel,
    our_cpm: CpmResult,
    reference_cpm: CpmResult,
    linked_refs: Iterable[str],
    rulepack: Mapping[str, Any],
    *,
    reference_name: str = "file_dates",
) -> RuleOutcome:
    """Compare our CPM against an independent CrossCheck CpmResult on linked refs and finish."""
    tol = int(_rp_val(rulepack, "cross_check_tolerance_wd", 1))
    cal = model.calendars[model.default_calendar_id]
    check_refs = sorted(set(linked_refs) | {our_cpm.finish_ref})
    mismatched: list[str] = []
    max_diff = 0
    diff_pair = (model.data_date.isoformat(), model.data_date.isoformat())
    compared = 0
    for ref in check_refs:
        if ref not in our_cpm.ef or ref not in reference_cpm.ef:
            continue
        compared += 1
        ef_diff = abs(workdays_between(cal, our_cpm.ef[ref], reference_cpm.ef[ref]))
        lf_diff = (
            abs(workdays_between(cal, our_cpm.lf[ref], reference_cpm.lf[ref]))
            if ref in our_cpm.lf and ref in reference_cpm.lf
            else 0
        )
        diff = max(ef_diff, lf_diff)
        if diff > max_diff:
            max_diff = diff
            if ef_diff >= lf_diff:
                diff_pair = (our_cpm.ef[ref].isoformat(), reference_cpm.ef[ref].isoformat())
            else:
                diff_pair = (our_cpm.lf[ref].isoformat(), reference_cpm.lf[ref].isoformat())
        if diff > tol:
            mismatched.append(ref)

    flagged = max_diff > tol
    payload = {
        "max_abs_diff_working_days": max_diff,
        "mismatched_activity_refs": mismatched[:20],
        "reference": reference_name,
        "computation_id": our_cpm.computation_id,
        "reference_computation_id": reference_cpm.computation_id,
        "compared_count": compared,
    }
    open_items = (
        (
            {
                "reason_code": "SCHEDULE_FIX_REQUIRED",
                "needed": "cpm_crosscheck_reconciliation",
                "from_role": "scheduler",
                "question": f"Reconcile {max_diff} wd CPM difference vs {reference_name}.",
                "answer_schema": {"resolution": "string"},
                "blocking": True,
                "owner_role": "scheduler",
            },
        )
        if flagged
        else ()
    )
    return RuleOutcome(
        rule_id=SR_11,
        checks=(
            CheckRecord(
                SR_11,
                "fail" if flagged else "pass",
                "cpm_cross_check",
                f"max diff {max_diff} wd vs {reference_name}",
            ),
        ),
        findings=(("cpm_cross_check", payload),),
        open_items=open_items,
        metadata={"flagged": flagged, "max_diff": max_diff, "diff_pair": diff_pair},
    )


def check_sr_4(
    *,
    flagged_dcma: set[str],
    sr11_flagged: bool,
    sr12_flagged: bool,
    hard_constraint_on_driving: bool,
    rulepack: Mapping[str, Any],
) -> RuleOutcome:
    """Determine overall schedule health status (`usable` / `restricted` / `unusable`)."""
    counted = set(_rp_val(rulepack, "sr4_counted_checks", ["DCMA-01", "DCMA-07", "DCMA-12"]))
    reasons: list[str] = []
    if sr12_flagged:
        reasons.append(SR_12)
    for cid in sorted(counted & flagged_dcma):
        reasons.append(cid)
    if hard_constraint_on_driving:
        reasons.append("DCMA-05")
    if sr11_flagged:
        reasons.append(SR_11)

    if sr12_flagged:
        status = HealthStatus.unusable
    elif reasons:
        status = HealthStatus.restricted
    else:
        status = HealthStatus.usable

    open_items = (
        (
            {
                "reason_code": "SCHEDULE_FIX_REQUIRED",
                "needed": "schedule_health_remediation",
                "from_role": "scheduler",
                "question": f"Resolve structural health triggers: {', '.join(reasons)}.",
                "answer_schema": {"fix_note": "string"},
                "blocking": True,
                "owner_role": "scheduler",
            },
        )
        if status != HealthStatus.usable
        else ()
    )
    return RuleOutcome(
        rule_id=SR_4,
        checks=(
            CheckRecord(
                SR_4,
                "fail" if status != HealthStatus.usable else "pass",
                "schedule_health",
                f"health_status={status.value}",
            ),
        ),
        open_items=open_items,
        metadata={"health_status": status, "restrict_reasons": tuple(reasons)},
    )


def evaluate_schedule_health(
    model: ScheduleModel,
    cpm: CpmResult | None,
    *,
    mismatched_ref: CpmResult | None,
    linked_refs: Iterable[str],
    rulepack: Mapping[str, Any],
    dcma_cfg: DcmaCatalogConfig,
) -> tuple[HealthResult, list[RuleOutcome]]:
    """Run SR-12, DCMA-01..14, SR-11, and SR-4 into a consolidated HealthResult."""
    outcomes: list[RuleOutcome] = []
    sr12 = check_sr_12(model)
    outcomes.append(sr12)
    sr12_flagged = sr12.checks[0].result == "fail"
    if sr12_flagged or cpm is None:
        sr4 = check_sr_4(
            flagged_dcma=set(),
            sr11_flagged=False,
            sr12_flagged=True,
            hard_constraint_on_driving=False,
            rulepack=rulepack,
        )
        outcomes.append(sr4)
        return (
            HealthResult(
                health_status=HealthStatus.unusable,
                flagged_check_ids=(),
                restrict_reasons=(SR_12,),
                checks=(),
            ),
            outcomes,
        )

    dcma_metrics = compute_dcma_metrics(model, cpm, rulepack)
    dcma_outcomes = evaluate_all_dcma(dcma_metrics, dcma_cfg)
    outcomes.extend(dcma_outcomes)
    flagged_dcma = {
        o.rule_id for o in dcma_outcomes if o.findings and o.findings[0][1].get("flagged") is True
    }

    sr11_flagged = False
    if mismatched_ref is not None:
        sr11 = check_sr_11(model, cpm, mismatched_ref, linked_refs, rulepack)
        outcomes.append(sr11)
        sr11_flagged = bool(sr11.metadata.get("flagged"))

    driving_refs = {
        ref for ref in linked_refs for path in cpm.driving_paths.get(ref, ()) for ref in path
    }
    hard_on_driving = any(
        ref in model.activities and model.activities[ref].constraint_type in HARD_CONSTRAINTS
        for ref in driving_refs
    )
    sr4 = check_sr_4(
        flagged_dcma=flagged_dcma,
        sr11_flagged=sr11_flagged,
        sr12_flagged=False,
        hard_constraint_on_driving=hard_on_driving,
        rulepack=rulepack,
    )
    outcomes.append(sr4)
    checks_tuple: tuple[MetricResult, ...] = tuple(dcma_metrics.values())
    return (
        HealthResult(
            health_status=sr4.metadata["health_status"],
            flagged_check_ids=tuple(sorted(flagged_dcma)),
            restrict_reasons=tuple(sr4.metadata["restrict_reasons"]),
            checks=checks_tuple,
        ),
        outcomes,
    )
