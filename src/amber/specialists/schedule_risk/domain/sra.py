"""Vectorised seeded Monte Carlo Schedule Risk Analysis (SR-15, DOC3 §P.3.2)."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import networkx as nx
import numpy as np
import numpy.typing as npt
from scipy.stats import norm  # pyright: ignore[reportMissingTypeStubs]

from amber.core.contract.tasks.schedule_risk import ChainStage
from amber.specialists.schedule_risk.config import rulepack_value
from amber.specialists.schedule_risk.domain.calendars import to_ordinal_index, workdays_between
from amber.specialists.schedule_risk.domain.lognormal import fit_two_quantile
from amber.specialists.schedule_risk.domain.rr import build_rr_assumption
from amber.specialists.schedule_risk.ids import computation_id
from amber.specialists.schedule_risk.models import (
    CpmResult,
    ItemFacts,
    RiskSummary,
    RrAssumption,
    ScheduleModel,
)

__all__ = ["run_sra"]


def _sra_param(cfg: Mapping[str, Any], key: str, default: int) -> int:
    return int(rulepack_value(cfg, "sra", key, default=default))


def _triangular_from_u(
    p50: float,
    p80: float,
    u: npt.NDArray[np.float64],
) -> npt.NDArray[np.float64]:
    """Invert a triangular CDF fitted to (p50, p80) on common uniform draws `u`."""
    half = (p80 - p50) / (1.0 - math.sqrt(0.4))
    if half <= p50:
        a = p50 - half
        c = p50
        b = p50 + half
    else:
        a = 0.0
        c = 0.0
        b = p80 / (1.0 - math.sqrt(0.2))
    span = b - a
    fc = (c - a) / span if span > 0 else 0.0
    out = np.empty_like(u)
    left = u <= fc
    out[left] = a + np.sqrt(np.maximum(0.0, u[left]) * span * max(c - a, 1e-12))
    out[~left] = b - np.sqrt(np.maximum(0.0, 1.0 - u[~left]) * span * max(b - c, 1e-12))
    return out


def _build_workday_lookup(
    model: ScheduleModel,
    horizon_days: int = 365 * 8,
) -> tuple[npt.NDArray[np.int32], list[date]]:
    """Build (calendar_day_to_wd, wd_to_date) using calendrical to_ordinal_index."""
    cal = model.calendars[model.default_calendar_id]
    end_date = model.data_date + timedelta(days=horizon_days)
    cd_to_wd = to_ordinal_index(cal, model.data_date, end_date)
    wd_to_date: list[date] = [model.data_date]
    cur = model.data_date
    while len(wd_to_date) <= int(cd_to_wd[-1]) + 365:
        cur = cur + timedelta(days=1)
        if cal.is_working(cur):
            wd_to_date.append(cur)
    return cd_to_wd, wd_to_date


def _forward_pass_vectorised(
    topo: list[str],
    model: ScheduleModel,
    durations: Mapping[str, npt.NDArray[np.float64]],
    n_iter: int,
) -> tuple[
    dict[str, npt.NDArray[np.float64]], dict[str, npt.NDArray[np.int32]], dict[str, list[str]]
]:
    """Run vectorised forward pass storing argmax predecessor index per (node, iter)."""
    incoming: dict[str, list[tuple[str, str, float]]] = {ref: [] for ref in topo}
    for rel in model.relationships:
        if rel.pred_ref in incoming and rel.succ_ref in incoming:
            incoming[rel.succ_ref].append((rel.pred_ref, rel.type, float(rel.lag_wd)))

    proj_cal = model.calendars[model.default_calendar_id]
    es: dict[str, npt.NDArray[np.float64]] = {}
    ef: dict[str, npt.NDArray[np.float64]] = {}
    binding_pred: dict[str, npt.NDArray[np.int32]] = {}
    pred_names: dict[str, list[str]] = {}

    for ref in topo:
        act = model.activities[ref]
        dur = durations[ref]
        preds = incoming[ref]
        pred_refs_list = [p[0] for p in preds]
        pred_names[ref] = pred_refs_list

        # Constraint early start floor
        floor_es = np.zeros(n_iter, dtype=np.float64)
        if act.constraint_date is not None and act.constraint_type.value in (
            "START_NO_EARLIER_THAN",
            "START_ON",
            "MUST_START_ON",
        ):
            floor_es.fill(
                float(max(0, workdays_between(proj_cal, model.data_date, act.constraint_date)))
            )

        if not preds:
            es[ref] = floor_es
            ef[ref] = es[ref] + dur
            binding_pred[ref] = np.full(n_iter, -1, dtype=np.int32)
            continue

        cand_es = np.empty((len(preds), n_iter), dtype=np.float64)
        for idx, (p_ref, rtype, lag) in enumerate(preds):
            if rtype == "FS":
                cand_es[idx] = ef[p_ref] + lag
            elif rtype == "SS":
                cand_es[idx] = es[p_ref] + lag
            elif rtype == "FF":
                cand_es[idx] = ef[p_ref] + lag - dur
            else:  # SF
                cand_es[idx] = es[p_ref] + lag - dur

        best_idx = np.argmax(cand_es, axis=0).astype(np.int32)
        best_val = np.take_along_axis(cand_es, best_idx[np.newaxis, :], axis=0)[0]
        use_floor = floor_es > best_val
        es[ref] = np.where(use_floor, floor_es, best_val)
        ef[ref] = es[ref] + dur
        binding_pred[ref] = np.where(use_floor, -1, best_idx)

    return ef, binding_pred, pred_names


def _criticality_by_item(
    topo: list[str],
    finish_ref: str,
    binding_pred: Mapping[str, npt.NDArray[np.int32]],
    pred_names: Mapping[str, list[str]],
    item_refs: Mapping[str, frozenset[str]],
    n_iter: int,
) -> dict[str, Decimal]:
    """Trace driving predecessors back from finish_ref for per-item criticality index."""
    on_path: dict[str, npt.NDArray[np.bool_]] = {ref: np.zeros(n_iter, dtype=bool) for ref in topo}
    if finish_ref in on_path:
        on_path[finish_ref].fill(True)

    for ref in reversed(topo):
        active = on_path[ref]
        if not np.any(active):
            continue
        bp = binding_pred[ref]
        preds = pred_names[ref]
        for idx, p_ref in enumerate(preds):
            mask = active & (bp == idx)
            if np.any(mask):
                on_path[p_ref] |= mask

    crit: dict[str, Decimal] = {}
    for item_id, refs in item_refs.items():
        if not refs:
            crit[item_id] = Decimal("0")
            continue
        item_active = np.zeros(n_iter, dtype=bool)
        for r in refs:
            if r in on_path:
                item_active |= on_path[r]
        share = float(np.mean(item_active))
        crit[item_id] = Decimal(str(round(share, 4)))
    return crit


def _sample_item_matrices(
    model: ScheduleModel,
    items: Sequence[ItemFacts],
    n_iter: int,
    rng: np.random.Generator,
    cfg: Mapping[str, Any],
) -> tuple[
    dict[str, npt.NDArray[np.float64]],
    dict[str, npt.NDArray[np.float64]],
    dict[str, frozenset[str]],
]:
    """Build lognormal and triangular duration arrays per activity_ref."""
    dur_log: dict[str, npt.NDArray[np.float64]] = {
        ref: np.full(n_iter, float(act.remaining_duration_wd), dtype=np.float64)
        for ref, act in model.activities.items()
    }
    dur_tri: dict[str, npt.NDArray[np.float64]] = {ref: arr.copy() for ref, arr in dur_log.items()}
    item_refs: dict[str, frozenset[str]] = {}

    for item in items:
        stage_ref = {r.stage: r.activity_ref for r in item.chain.stages if r.activity_ref}
        tracked = frozenset(r for r in stage_ref.values() if r in model.activities)
        item_refs[item.item_id] = tracked

        target_ref = stage_ref.get(ChainStage.FABRICATION) or stage_ref.get(ChainStage.DELIVER)
        lt = item.lead_time
        if (
            target_ref
            and target_ref in dur_log
            and lt is not None
            and lt.spread_present
            and lt.p80_days > lt.p50_days
        ):
            mu, sigma = fit_two_quantile(float(lt.p50_days), float(lt.p80_days))
            z = rng.standard_normal(n_iter)
            log_days = np.exp(mu + sigma * z)
            u = np.asarray(norm.cdf(z), dtype=np.float64)  # pyright: ignore[reportUnknownMemberType]
            tri_days = _triangular_from_u(float(lt.p50_days), float(lt.p80_days), u)
            factor = 5.0 / 7.0 if lt.milestone_pair.calendar == "CALENDAR_DAYS" else 1.0
            dur_log[target_ref] = log_days * factor
            dur_tri[target_ref] = tri_days * factor

        rr: RrAssumption = build_rr_assumption(model, item.chain, item.compliance, cfg)
        rev_ref = stage_ref.get(ChainStage.SUBMITTAL_REVIEW) or target_ref
        if rev_ref and rev_ref in dur_log and float(rr.probability) > 0.0:
            rr_draw = rng.random(n_iter) < float(rr.probability)
            if rr.extra_cycle_working_days is not None:
                ext_wd = float(rr.extra_cycle_working_days)
            elif rr.extra_cycle_calendar_days is not None:
                ext_wd = float(rr.extra_cycle_calendar_days) * 5.0 / 7.0
            else:
                ext_wd = 0.0
            add_rr = np.where(rr_draw, ext_wd, 0.0)
            dur_log[rev_ref] = dur_log[rev_ref] + add_rr
            dur_tri[rev_ref] = dur_tri[rev_ref] + add_rr

    return dur_log, dur_tri, item_refs


def run_sra(
    model: ScheduleModel,
    base_cpm: CpmResult,
    items: Sequence[ItemFacts],
    *,
    iterations: int | None = None,
    seed: int = 0,
    cfg: Mapping[str, Any],
) -> RiskSummary:
    """Run seeded Monte Carlo SRA returning P50/P80 finish dates and shape sensitivity."""
    default_it = _sra_param(cfg, "default_iterations", 2000)
    max_it = _sra_param(cfg, "max_iterations", 10000)
    shape_limit = _sra_param(cfg, "shape_sensitive_wd", 5)

    req_it = default_it if iterations is None else iterations
    n_iter = min(max(1, req_it), max_it)

    rng = np.random.Generator(np.random.PCG64(seed))

    g: nx.DiGraph[str] = nx.DiGraph()
    g.add_nodes_from(model.activities.keys())
    for rel in model.relationships:
        if rel.pred_ref in model.activities and rel.succ_ref in model.activities:
            g.add_edge(rel.pred_ref, rel.succ_ref)  # type: ignore[arg-type]
    topo = list(nx.topological_sort(g))

    dur_log, dur_tri, item_refs = _sample_item_matrices(model, items, n_iter, rng, cfg)
    ef_log, bp_log, pred_names = _forward_pass_vectorised(topo, model, dur_log, n_iter)
    ef_tri, _, _ = _forward_pass_vectorised(topo, model, dur_tri, n_iter)

    fin_ref = model.project_finish_ref
    fin_log = ef_log[fin_ref]
    fin_tri = ef_tri[fin_ref]

    p50_wd = round(float(np.percentile(fin_log, 50)))
    p80_wd = round(float(np.percentile(fin_log, 80)))
    tri_p80_wd = round(float(np.percentile(fin_tri, 80)))
    delta_p80_wd = abs(p80_wd - tri_p80_wd)

    _, wd_to_date = _build_workday_lookup(model)
    max_idx = len(wd_to_date) - 1
    p50_date = wd_to_date[min(max(0, p50_wd), max_idx)]
    p80_date = wd_to_date[min(max(0, p80_wd), max_idx)]

    crit = _criticality_by_item(topo, fin_ref, bp_log, pred_names, item_refs, n_iter)
    comp_id = computation_id(
        "SRA",
        model.schedule_version_id,
        base_cpm.computation_id,
        n_iter,
        seed,
        sorted(item_refs.keys()),
    )
    return RiskSummary(
        finish_p50_date=p50_date,
        finish_p80_date=p80_date,
        iterations=n_iter,
        seed=seed,
        criticality_index=crit,
        sensitivity_delta_p80_wd=delta_p80_wd,
        shape_sensitive=delta_p80_wd > shape_limit,
        computation_id=comp_id,
    )
