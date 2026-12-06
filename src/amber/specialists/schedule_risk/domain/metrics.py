"""DCMA-01..14 and PC-01..08 metric computations (no flag decisions) (DOC3 §P.3.2, §P.3.6)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from amber.core.contract.tasks.schedule_risk import (
    DATE_HELD_CONSTRAINTS,
    HARD_CONSTRAINTS,
    ChainStage,
)
from amber.specialists.schedule_risk.config import rulepack_value
from amber.specialists.schedule_risk.domain.calendars import add_workdays, workdays_between
from amber.specialists.schedule_risk.domain.cpm import run_cpm
from amber.specialists.schedule_risk.domain.graph import orphan_activities
from amber.specialists.schedule_risk.domain.whatif import delay_override, finish_effect
from amber.specialists.schedule_risk.models import (
    Activity,
    CpmResult,
    LeadTimeView,
    MetricResult,
    ProcurementChain,
    ScheduleModel,
)

__all__ = ["compute_dcma_metrics", "compute_pc_metrics"]


def _rp_val(rulepack: Mapping[str, Any], *path: str, default: Any = None) -> Any:
    return rulepack_value(rulepack, *path, default=default)


def _is_incomplete(act: Activity) -> bool:
    return act.actual_finish is None


def _is_task_like(act: Activity) -> bool:
    return act.activity_type not in ("loe", "wbs_summary")


def _pct(count: int, denom: int) -> Decimal:
    if denom <= 0:
        return Decimal("0")
    return (Decimal(count * 100) / Decimal(denom)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def compute_dcma_metrics(
    model: ScheduleModel,
    cpm: CpmResult,
    rulepack: Mapping[str, Any],
) -> dict[str, MetricResult]:
    """Compute DCMA-01..14 raw metric values without evaluating thresholds."""
    results: dict[str, MetricResult] = {}
    cal = model.calendars[model.default_calendar_id]
    incomplete = [a for a in model.activities.values() if _is_incomplete(a) and _is_task_like(a)]
    inc_refs = {a.activity_ref for a in incomplete}
    denom_inc = len(incomplete)

    # DCMA-01: Logic (incomplete tasks missing pred/succ, excluding start/finish milestones)
    missing_pred, missing_succ = orphan_activities(model.activities, model.relationships)
    open_end_refs = sorted(
        {
            ref
            for ref in (*missing_pred, *missing_succ)
            if ref in inc_refs
            and not (
                model.activities[ref].activity_type == "start_milestone"
                and ref in missing_pred
                and ref not in missing_succ
            )
            and not (
                model.activities[ref].activity_type == "finish_milestone"
                and ref in missing_succ
                and ref not in missing_pred
            )
        }
    )
    results["DCMA-01"] = MetricResult(
        "DCMA-01",
        _pct(len(open_end_refs), denom_inc),
        len(open_end_refs),
        denom_inc,
        tuple(open_end_refs[:20]),
    )

    # DCMA-02: Leads (negative lag count)
    lead_refs = sorted({f"{r.pred_ref}->{r.succ_ref}" for r in model.relationships if r.lag_wd < 0})
    total_rels = len(model.relationships)
    results["DCMA-02"] = MetricResult(
        "DCMA-02", Decimal(len(lead_refs)), len(lead_refs), total_rels, tuple(lead_refs[:20])
    )

    # DCMA-03: Lags (% positive lag)
    lag_refs = sorted({f"{r.pred_ref}->{r.succ_ref}" for r in model.relationships if r.lag_wd > 0})
    results["DCMA-03"] = MetricResult(
        "DCMA-03", _pct(len(lag_refs), total_rels), len(lag_refs), total_rels, tuple(lag_refs[:20])
    )

    # DCMA-04: FS %
    fs_count = sum(1 for r in model.relationships if r.type == "FS")
    non_fs = sorted(f"{r.pred_ref}->{r.succ_ref}" for r in model.relationships if r.type != "FS")
    results["DCMA-04"] = MetricResult(
        "DCMA-04",
        Decimal("100") if total_rels == 0 else _pct(fs_count, total_rels),
        fs_count,
        total_rels,
        tuple(non_fs[:20]),
    )

    # DCMA-05: Hard constraints
    hard_refs = sorted(a.activity_ref for a in incomplete if a.constraint_type in HARD_CONSTRAINTS)
    results["DCMA-05"] = MetricResult(
        "DCMA-05", _pct(len(hard_refs), denom_inc), len(hard_refs), denom_inc, tuple(hard_refs[:20])
    )

    # DCMA-06: High float (> 44 wd)
    hf_refs = sorted(
        a.activity_ref for a in incomplete if cpm.total_float_wd.get(a.activity_ref, 0) > 44
    )
    results["DCMA-06"] = MetricResult(
        "DCMA-06", _pct(len(hf_refs), denom_inc), len(hf_refs), denom_inc, tuple(hf_refs[:20])
    )

    # DCMA-07: Negative float count
    nf_refs = sorted(
        a.activity_ref for a in incomplete if cpm.total_float_wd.get(a.activity_ref, 0) < 0
    )
    results["DCMA-07"] = MetricResult(
        "DCMA-07", Decimal(len(nf_refs)), len(nf_refs), denom_inc, tuple(nf_refs[:20])
    )

    # DCMA-08: High duration (> 44 wd)
    hd_refs = sorted(a.activity_ref for a in incomplete if a.original_duration_wd > 44)
    results["DCMA-08"] = MetricResult(
        "DCMA-08", _pct(len(hd_refs), denom_inc), len(hd_refs), denom_inc, tuple(hd_refs[:20])
    )

    # DCMA-09: Invalid dates (actuals after data_date or forecasts before data_date)
    invalid_refs: list[str] = []
    for a in model.activities.values():
        bad_actual = (a.actual_start is not None and a.actual_start > model.data_date) or (
            a.actual_finish is not None and a.actual_finish > model.data_date
        )
        bad_forecast = a.actual_finish is None and (
            cpm.es[a.activity_ref] < model.data_date and a.actual_start is None
        )
        if bad_actual or bad_forecast:
            invalid_refs.append(a.activity_ref)
    invalid_refs.sort()
    results["DCMA-09"] = MetricResult(
        "DCMA-09",
        Decimal(len(invalid_refs)),
        len(invalid_refs),
        len(model.activities),
        tuple(invalid_refs[:20]),
    )

    # DCMA-10: Resources (report only)
    results["DCMA-10"] = MetricResult("DCMA-10", None, None, None, (), skip_reason="report_only")

    # DCMA-11, DCMA-13, DCMA-14 require baseline
    if not model.baseline_present:
        results["DCMA-11"] = MetricResult(
            "DCMA-11", None, None, None, (), skip_reason="no_baseline"
        )
        results["DCMA-13"] = MetricResult(
            "DCMA-13", None, None, None, (), skip_reason="no_baseline"
        )
        results["DCMA-14"] = MetricResult(
            "DCMA-14", None, None, None, (), skip_reason="no_baseline"
        )
    else:
        baselined = [a for a in model.activities.values() if a.baseline_finish is not None]
        missed = sorted(
            a.activity_ref
            for a in baselined
            if (a.actual_finish or cpm.ef[a.activity_ref]) > (a.baseline_finish or date.max)
        )
        results["DCMA-11"] = MetricResult(
            "DCMA-11",
            _pct(len(missed), len(baselined)),
            len(missed),
            len(baselined),
            tuple(missed[:20]),
        )
        crit_len = max(1, workdays_between(cal, model.data_date, cpm.finish_date))
        fin_tf = cpm.total_float_wd.get(cpm.finish_ref, 0)
        cpli = (Decimal(crit_len + fin_tf) / Decimal(crit_len)).quantize(
            Decimal("0.001"), rounding=ROUND_HALF_UP
        )
        results["DCMA-13"] = MetricResult("DCMA-13", cpli, crit_len + fin_tf, crit_len, ())
        due = [a for a in baselined if (a.baseline_finish or date.max) <= model.data_date]
        completed_due = [a for a in due if a.actual_finish is not None]
        bei = (
            Decimal("1.000")
            if not due
            else (Decimal(len(completed_due)) / Decimal(len(due))).quantize(
                Decimal("0.001"), rounding=ROUND_HALF_UP
            )
        )
        results["DCMA-14"] = MetricResult("DCMA-14", bei, len(completed_due), len(due), ())

    # DCMA-12: Critical path test (delay a critical activity by cp_test_delay_wd)
    delay_wd = int(_rp_val(rulepack, "dcma", "cp_test_delay_wd", default=600))
    crit_candidates = sorted(
        a.activity_ref
        for a in incomplete
        if cpm.total_float_wd.get(a.activity_ref, 1) == 0 and a.activity_ref != cpm.finish_ref
    )
    if not crit_candidates:
        results["DCMA-12"] = MetricResult("DCMA-12", Decimal("0"), 0, 0, ())
    else:
        probe_ref = crit_candidates[0]
        target_ef = add_workdays(cal, cpm.ef[probe_ref], delay_wd)
        try:
            probe_cpm = run_cpm(model, overrides=[delay_override(probe_ref, target_ef)])
            shift = finish_effect(cal, cpm, probe_cpm)
            diff = abs(shift - delay_wd)
            results["DCMA-12"] = MetricResult(
                "DCMA-12",
                Decimal(diff),
                shift,
                delay_wd,
                (probe_ref,) if diff else (),
                operands=(shift, delay_wd),
            )
        except ValueError:
            results["DCMA-12"] = MetricResult("DCMA-12", None, None, None, (), skip_reason="cycle")

    return results


def _pc_param(rulepack: Mapping[str, Any], key: str, default: int) -> int:
    return int(rulepack_value(rulepack, "pc", key, default=default))


def compute_pc_metrics(
    model: ScheduleModel,
    cpm: CpmResult,
    chains: Mapping[str, ProcurementChain],
    lead_times: Mapping[str, LeadTimeView],
    rulepack: Mapping[str, Any],
    *,
    spec_review_periods_wd: Mapping[str, int] | None = None,
) -> dict[str, MetricResult]:
    """Compute PC-01..08 procurement-structure metric values."""
    gap_limit_wd = _pc_param(rulepack, "delivery_to_set_wd", 5)
    high_dur_wd = _pc_param(rulepack, "high_duration_wd", 44)
    cal = model.calendars[model.default_calendar_id]
    results: dict[str, MetricResult] = {}
    succ_map: dict[str, set[str]] = {}
    for rel in model.relationships:
        succ_map.setdefault(rel.pred_ref, set()).add(rel.succ_ref)

    # PC-01: Long-lead item with no logic link to its install/set activity
    pc01_refs: list[str] = []
    pc02_refs: list[str] = []
    pc03_refs: list[str] = []
    pc04_refs: list[str] = []
    pc05_refs: list[str] = []
    pc06_refs: list[str] = []
    pc07_refs: list[str] = []
    pc08_refs: list[str] = []
    min_pc03_margin: int | None = None
    min_pc03_ops: tuple[int, int] | None = None
    min_pc04_margin: int | None = None
    min_pc04_ops: tuple[int, int] | None = None
    max_pc05_dur: Decimal = Decimal("0")
    pc05_durs: list[str] = []
    min_pc06_margin: Decimal | None = None
    min_pc06_ops: tuple[str, str] | None = None
    min_gap_found: int | None = None
    min_pc07_dates: tuple[str, str] | None = None

    for item_id, chain in chains.items():
        stage_refs = {row.stage: row.activity_ref for row in chain.stages if row.activity_ref}
        del_ref = stage_refs.get(ChainStage.DELIVER)
        set_ref = stage_refs.get(ChainStage.SET)
        if del_ref and set_ref:
            # Reachable check from del_ref to set_ref
            seen: set[str] = set()
            stack = [del_ref]
            while stack:
                cur = stack.pop()
                if cur in seen:
                    continue
                seen.add(cur)
                stack.extend(succ_map.get(cur, ()))
            if set_ref not in seen:
                pc01_refs.append(del_ref)
            if del_ref in cpm.ef and set_ref in cpm.es:
                gap = workdays_between(cal, cpm.ef[del_ref], cpm.es[set_ref])
                if min_gap_found is None or gap < min_gap_found:
                    min_gap_found = gap
                    min_pc07_dates = (cpm.ef[del_ref].isoformat(), cpm.es[set_ref].isoformat())
                if gap < gap_limit_wd:
                    pc07_refs.append(del_ref)
        elif del_ref and not set_ref:
            pc01_refs.append(del_ref)

        if del_ref and del_ref in model.activities:
            d_act = model.activities[del_ref]
            if d_act.constraint_type in DATE_HELD_CONSTRAINTS:
                pc02_refs.append(del_ref)

        lt = lead_times.get(item_id)
        if lt and del_ref and del_ref in cpm.ef:
            sched_wd = workdays_between(cal, model.data_date, cpm.ef[del_ref])
            p50_wd = round(lt.p50_days * 5 / 7)
            pc03_margin = sched_wd - p50_wd
            if min_pc03_margin is None or pc03_margin < min_pc03_margin:
                min_pc03_margin = pc03_margin
                min_pc03_ops = (sched_wd, p50_wd)
            if pc03_margin < 0:
                pc03_refs.append(del_ref)
            spread_wd = max(0, round((lt.p80_days - lt.p50_days) * 5 / 7))
            del_tf = cpm.total_float_wd.get(del_ref, 0)
            pc04_margin = del_tf - spread_wd
            if min_pc04_margin is None or pc04_margin < min_pc04_margin:
                min_pc04_margin = pc04_margin
                min_pc04_ops = (del_tf, spread_wd)
            if pc04_margin < 0:
                pc04_refs.append(del_ref)

        for row in chain.stages:
            if (
                row.activity_ref
                and row.activity_ref in model.activities
                and (chain.single_bar or row.stage in (ChainStage.FABRICATION, ChainStage.DELIVER))
            ):
                dur_wd = model.activities[row.activity_ref].original_duration_wd
                pc05_durs.append(str(dur_wd))
                if dur_wd > max_pc05_dur:
                    max_pc05_dur = dur_wd
                if dur_wd > high_dur_wd:
                    pc05_refs.append(row.activity_ref)

        rev_ref = stage_refs.get(ChainStage.SUBMITTAL_REVIEW)
        if (
            spec_review_periods_wd
            and item_id in spec_review_periods_wd
            and rev_ref is not None
            and rev_ref in model.activities
        ):
            rev_dur = model.activities[rev_ref].original_duration_wd
            spec_dur = spec_review_periods_wd[item_id]
            pc06_margin = rev_dur - spec_dur
            if min_pc06_margin is None or pc06_margin < min_pc06_margin:
                min_pc06_margin = pc06_margin
                min_pc06_ops = (str(rev_dur), str(spec_dur))
            if pc06_margin < 0:
                pc06_refs.append(rev_ref)

        for row in chain.stages:
            if not row.activity_ref or row.activity_ref not in model.activities:
                continue
            act = model.activities[row.activity_ref]
            if act.calendar_id is None or act.calendar_id not in model.calendars:
                pc08_refs.append(act.activity_ref)
            elif row.stage == ChainStage.FABRICATION:
                act_cal = model.calendars[act.calendar_id]
                if len(act_cal.work_weekdays) == 7 and not act.notes_text.strip():
                    pc08_refs.append(act.activity_ref)

    results["PC-01"] = MetricResult(
        "PC-01",
        Decimal(len(pc01_refs)),
        len(pc01_refs),
        len(chains),
        tuple(sorted(set(pc01_refs))[:20]),
    )
    results["PC-02"] = MetricResult(
        "PC-02",
        Decimal(len(pc02_refs)),
        len(pc02_refs),
        len(chains),
        tuple(sorted(set(pc02_refs))[:20]),
    )
    results["PC-03"] = MetricResult(
        "PC-03",
        Decimal(min_pc03_margin) if min_pc03_margin is not None else None,
        len(pc03_refs),
        len(chains),
        tuple(sorted(set(pc03_refs))[:20]),
        skip_reason=None if min_pc03_margin is not None else "no_lead_time_or_deliver",
        operands=min_pc03_ops or (),
    )
    results["PC-04"] = MetricResult(
        "PC-04",
        Decimal(min_pc04_margin) if min_pc04_margin is not None else None,
        len(pc04_refs),
        len(chains),
        tuple(sorted(set(pc04_refs))[:20]),
        skip_reason=None if min_pc04_margin is not None else "no_lead_time_or_deliver",
        operands=min_pc04_ops or (),
    )
    results["PC-05"] = MetricResult(
        "PC-05",
        Decimal(max_pc05_dur),
        len(pc05_refs),
        len(chains),
        tuple(sorted(set(pc05_refs))[:20]),
        operands=tuple(pc05_durs) if pc05_durs else ("0",),
    )
    if min_pc06_margin is None:
        results["PC-06"] = MetricResult(
            "PC-06", None, None, None, (), skip_reason="no_spec_citation"
        )
    else:
        results["PC-06"] = MetricResult(
            "PC-06",
            Decimal(min_pc06_margin),
            len(pc06_refs),
            len(chains),
            tuple(sorted(set(pc06_refs))[:20]),
            operands=min_pc06_ops or (),
        )
    results["PC-07"] = MetricResult(
        "PC-07",
        Decimal(min_gap_found) if min_gap_found is not None else None,
        len(pc07_refs),
        len(chains),
        tuple(sorted(set(pc07_refs))[:20]),
        skip_reason=None if min_gap_found is not None else "no_deliver_set_pair",
        operands=min_pc07_dates or (),
    )
    results["PC-08"] = MetricResult(
        "PC-08",
        Decimal(len(pc08_refs)),
        len(pc08_refs),
        len(chains),
        tuple(sorted(set(pc08_refs))[:20]),
    )
    return results
