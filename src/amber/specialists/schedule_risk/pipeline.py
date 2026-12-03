"""Deterministic pipeline steps for schedule delivery risk (DOC3 §P.3.4, ablation A9)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from amber.core.agent import PipelineSpec, Step, UnitState
from amber.core.contract.tasks.schedule_risk import (
    ChainStage,
    LinkBasis,
    LinkStatus,
    MitigationCode,
    RiskClass,
    default_risk_seed,
)
from amber.core.specialist import RunContext
from amber.specialists.schedule_risk.config import rulepack_value
from amber.specialists.schedule_risk.domain.decision_date import latest_start_for
from amber.specialists.schedule_risk.domain.graph import find_cycles
from amber.specialists.schedule_risk.domain.linking import candidate_activities
from amber.specialists.schedule_risk.domain.metrics import compute_pc_metrics
from amber.specialists.schedule_risk.models import (
    LinkRecord,
    LinkRecordSet,
    RegisterRow,
)
from amber.specialists.schedule_risk.rules.dcma import evaluate_all_pc
from amber.specialists.schedule_risk.rules.gates import check_sr_1, check_sr_2
from amber.specialists.schedule_risk.rules.procurement import check_sr_10
from amber.specialists.schedule_risk.session import ScheduleSession
from amber.specialists.schedule_risk.tools import (
    BuildChainArgs,
    BuildChainTool,
    CrossCheckCpmArgs,
    CrossCheckCpmTool,
    EvaluateItemArgs,
    EvaluateItemTool,
    GetComplianceViewArgs,
    GetComplianceViewTool,
    GetLeadTimeArgs,
    GetLeadTimeTool,
    GetPrequalNoticesArgs,
    GetPrequalNoticesTool,
    GetRegisterRowArgs,
    GetRegisterRowTool,
    LoadScheduleArgs,
    LoadScheduleTool,
    RunCpmArgs,
    RunCpmTool,
    RunHealthChecksArgs,
    RunHealthChecksTool,
    RunRiskAnalysisArgs,
    RunRiskAnalysisTool,
)

__all__ = ["PIPELINES"]


async def _code_schedule_phase(ctx: RunContext, state: UnitState) -> dict[str, Any]:
    session = state.data
    if not isinstance(session, ScheduleSession):
        raise TypeError("UnitState.data must be a ScheduleSession")
    if session.primary_schedule_handle is None:
        if session.parse_error or (
            session.schedule_source_path is None and session.schedule_document_id is None
        ):
            session.rule_outcomes.append(check_sr_1(None, session.parse_error))
            return {"usable": False}
        await LoadScheduleTool(session).run(
            LoadScheduleArgs(
                schedule_document_id=session.schedule_document_id,
                project_selector=session.project_selector,
            ),
            ctx,
        )
    model = session.primary_model()
    if model is None:
        session.rule_outcomes.append(check_sr_1(None, "Schedule load failed"))
        return {"usable": False}

    cycles = find_cycles(model.relationships)
    if not cycles and session.base_cpm() is None:
        await RunCpmTool(session).run(RunCpmArgs(schedule_id=session.primary_schedule_handle), ctx)

    health_res = await RunHealthChecksTool(session).run(
        RunHealthChecksArgs(schedule_id=session.primary_schedule_handle), ctx
    )
    if not cycles and session.base_cpm() is not None:
        await CrossCheckCpmTool(session).run(
            CrossCheckCpmArgs(cpm_run_ref=session.base_cpm_handle), ctx
        )

    lt_flat = {item_id: views[0] for item_id, views in session.lead_times.items() if views}
    po_dates: dict[str, date] = {}
    for row in session.register_rows.values():
        if row.po_date is not None:
            po_dates[row.document_id] = row.po_date
    sr2 = check_sr_2(
        model,
        lt_flat,
        po_dates,
        as_of=ctx.clock.today(),
        rulepack=session.cfg,
    )
    session.rule_outcomes.append(sr2)
    session.is_stale = bool(sr2.findings)
    session.is_indicative = bool(sr2.metadata.get("indicative", False))
    for st_type, payload in sr2.findings:
        if st_type == "stale_input" and payload.get("input_kind") == "lead_time_result":
            session.stale_lt_result_ids.add(str(payload["input_ref"]))

    return {
        "schedule_id": session.primary_schedule_handle,
        "health_status": health_res.health_status.value,
        "usable": session.schedule_usable(),
    }


async def _code_link_phase(ctx: RunContext, state: UnitState) -> dict[str, Any]:
    session = state.data
    if not isinstance(session, ScheduleSession):
        raise TypeError("UnitState.data must be a ScheduleSession")
    model = session.primary_model()
    if model is None:
        return {"linked": 0}

    target_items = (
        [it for it in session.items if it.item_id == state.unit_id]
        if state.unit_id != "run"
        else list(session.items)
    )
    fuzzy_min = Decimal(str(rulepack_value(session.cfg, "link_fuzzy_min", default="85"))) / Decimal(
        "100"
    )

    for item in target_items:
        # Resolve optional submittal register row & upstream lead-time/compliance if IDs are given.
        reg_rows: list[RegisterRow] = []
        seen_reg_keys: set[tuple[str, str | None, str | None]] = set()
        if item.submittal_id:
            for doc_id in item.procurement_log_document_ids:
                res = await GetRegisterRowTool(session).run(
                    GetRegisterRowArgs(
                        document_id=doc_id, submittal_id=item.submittal_id, item_id=item.item_id
                    ),
                    ctx,
                )
                row = session.register_rows.get(item.item_id)
                if res.found and row is not None and row.document_id == doc_id:
                    rkey = (row.document_id, row.submittal_id, row.revision)
                    if rkey not in seen_reg_keys:
                        seen_reg_keys.add(rkey)
                        reg_rows.append(row)
        if item.lead_time_result_id and item.item_id not in session.lead_times:
            await GetLeadTimeTool(session).run(
                GetLeadTimeArgs(result_id=item.lead_time_result_id, item_id=item.item_id), ctx
            )
        if item.compliance_result_id and item.item_id not in session.compliance_views:
            await GetComplianceViewTool(session).run(
                GetComplianceViewArgs(result_id=item.compliance_result_id, item_id=item.item_id),
                ctx,
            )

        # If Pass 1 agentic loop already linked DELIVER and caller didn't override, keep it.
        existing_map = session.links_by_item.setdefault(item.item_id, {})
        if ChainStage.DELIVER in existing_map and not item.activity_refs:
            session.link_sets[item.item_id] = LinkRecordSet(
                item_id=item.item_id, links_by_stage=dict(existing_map)
            )
            continue

        # Direct caller_supplied links (deterministic).
        if item.activity_refs:
            valid_refs: list[str] = []
            constraint_only = False
            loe_only = False
            for ref in item.activity_refs:
                act = model.activities.get(ref)
                if act is None:
                    continue
                if act.activity_type in ("loe", "wbs_summary"):
                    loe_only = True
                    continue
                valid_refs.append(ref)
            if valid_refs:
                primary_ref = valid_refs[0]
                rec = LinkRecord(
                    item_id=item.item_id,
                    activity_ref=primary_ref,
                    chain_stage=ChainStage.DELIVER,
                    link_basis=LinkBasis.caller_supplied,
                    link_status=LinkStatus.confirmed_by_caller,
                    alternate_activity_refs=tuple(valid_refs[1:]),
                )
                existing_map[ChainStage.DELIVER] = rec
                # Map extra caller refs to SET if a milestone/set activity exists in refs.
                for extra in valid_refs[1:]:
                    act_extra = model.activities[extra]
                    if "set" in act_extra.name.casefold() or "install" in act_extra.name.casefold():
                        existing_map[ChainStage.SET] = LinkRecord(
                            item_id=item.item_id,
                            activity_ref=extra,
                            chain_stage=ChainStage.SET,
                            link_basis=LinkBasis.caller_supplied,
                            link_status=LinkStatus.confirmed_by_caller,
                        )
                        break
                session.link_sets[item.item_id] = LinkRecordSet(
                    item_id=item.item_id, links_by_stage=dict(existing_map)
                )
                continue
            reason = (
                "loe_or_summary_only"
                if loe_only
                else ("constraint_only" if constraint_only else "no_match")
            )
            session.link_sets[item.item_id] = LinkRecordSet(
                item_id=item.item_id,
                links_by_stage={},
                unlinked_reason=reason,  # type: ignore[arg-type]
            )
            continue

        cands = candidate_activities(model, item, k=5, register_rows=reg_rows)
        if not cands:
            has_text = bool(
                (item.description or "").strip() or item.spec_section or item.submittal_id
            )
            session.link_sets[item.item_id] = LinkRecordSet(
                item_id=item.item_id,
                links_by_stage={},
                candidates=(),
                unlinked_reason="no_match" if has_text else "no_linking_text",
            )
            continue

        top = cands[0]
        if top.basis == LinkBasis.name_similarity_only and top.score < fuzzy_min:
            session.link_sets[item.item_id] = LinkRecordSet(
                item_id=item.item_id,
                links_by_stage={},
                candidates=tuple(cands),
                unlinked_reason="no_match",
            )
            continue

        tied = [c.activity_ref for c in cands[1:] if c.score == top.score]
        status = (
            LinkStatus.confirmed_by_caller
            if top.basis == LinkBasis.caller_supplied
            else LinkStatus.proposed
        )
        rec = LinkRecord(
            item_id=item.item_id,
            activity_ref=top.activity_ref,
            chain_stage=ChainStage.DELIVER,
            link_basis=top.basis,
            link_status=status,
            alternate_activity_refs=tuple(tied),
        )
        existing_map[ChainStage.DELIVER] = rec
        session.link_sets[item.item_id] = LinkRecordSet(
            item_id=item.item_id,
            links_by_stage=dict(existing_map),
            candidates=tuple(cands),
        )

    return {"linked": sum(1 for s in session.link_sets.values() if s.links_by_stage)}


async def _code_evaluate_phase(ctx: RunContext, state: UnitState) -> dict[str, Any]:
    session = state.data
    if not isinstance(session, ScheduleSession):
        raise TypeError("UnitState.data must be a ScheduleSession")
    model = session.primary_model()
    if model is None:
        return {"evaluated": 0}

    # Check cross-item shared DELIVER activity collision (§P.3.5) without split declaration.
    seen_deliver: dict[str, list[str]] = {}
    for iid, lset in session.link_sets.items():
        dlnk = lset.links_by_stage.get(ChainStage.DELIVER)
        if dlnk is not None:
            seen_deliver.setdefault(dlnk.activity_ref, []).append(iid)
    for _ref, holders in seen_deliver.items():
        if len(holders) > 1:
            session.dispute_link_items.update(holders)

    for item in session.items:
        if item.lead_time_result_id and item.item_id not in session.lead_times:
            await GetLeadTimeTool(session).run(
                GetLeadTimeArgs(result_id=item.lead_time_result_id, item_id=item.item_id), ctx
            )
        if item.compliance_result_id and item.item_id not in session.compliance_views:
            await GetComplianceViewTool(session).run(
                GetComplianceViewArgs(result_id=item.compliance_result_id, item_id=item.item_id),
                ctx,
            )
        await BuildChainTool(session).run(
            BuildChainArgs(item_id=item.item_id, schedule_id=session.primary_schedule_handle), ctx
        )
        await EvaluateItemTool(session).run(
            EvaluateItemArgs(item_id=item.item_id, schedule_id=session.primary_schedule_handle), ctx
        )

    base = session.base_cpm()
    if base is not None and session.chains:
        lt_map = {k: v[0] for k, v in session.lead_times.items() if v}
        pc_metrics = compute_pc_metrics(model, base, session.chains, lt_map, session.cfg)
        session.rule_outcomes.extend(evaluate_all_pc(pc_metrics, session.dcma_cfg, session.cfg))

    for sc in session.scenarios:
        if sc.company_id:
            await GetPrequalNoticesTool(session).run(
                GetPrequalNoticesArgs(company_id=sc.company_id), ctx
            )
        await EvaluateItemTool(session).run(
            EvaluateItemArgs(
                item_id=sc.item_id,
                scenario_label=sc.scenario_label,
                schedule_id=session.primary_schedule_handle,
            ),
            ctx,
        )

    # SRA on Large or explicit run_risk_analysis=True when acyclic.
    run_sra_flag = getattr(session.task, "run_risk_analysis", None)
    should_sra = (run_sra_flag is True) or (run_sra_flag is None and ctx.size == "large")
    if should_sra and session.base_cpm() is not None and session.items:
        iters = getattr(session.task, "risk_iterations", None)
        seed = getattr(session.task, "risk_seed", None)
        if seed is None:
            seed = default_risk_seed(ctx.request.request_id)
        await RunRiskAnalysisTool(session).run(
            RunRiskAnalysisArgs(
                schedule_id=session.primary_schedule_handle,
                item_ids=[it.item_id for it in session.items],
                iterations=iters,
                seed=int(seed),
            ),
            ctx,
        )

    return {"evaluated": len(session.evaluations)}


async def _code_mitigate_phase(ctx: RunContext, state: UnitState) -> dict[str, Any]:
    del ctx
    session = state.data
    if not isinstance(session, ScheduleSession):
        raise TypeError("UnitState.data must be a ScheduleSession")
    model = session.primary_model()
    base = session.base_cpm()
    if model is None or base is None or session.is_stale:
        return {"mitigated": 0}

    max_items = int(rulepack_value(session.cfg, "max_mitigation_items", default=10))
    at_risk: list[tuple[date, str, RiskClass]] = []
    for item in session.items:
        dec = session.decisions.get((item.item_id, None, "stated"))
        ev = session.evaluations.get((item.item_id, None, "stated"))
        if dec is None or ev is None:
            continue
        if dec.risk_class in (RiskClass.can_delay_finish, RiskClass.watch):
            chain = session.chains.get(item.item_id)
            dec_date = latest_start_for(model, base, chain, ev, session.cfg) if chain else None
            sort_dt = dec_date or date.max
            at_risk.append((sort_dt, item.item_id, dec.risk_class))

    at_risk.sort(key=lambda t: (t[0], t[1]))
    chosen_items = at_risk[:max_items]
    for _sort_dt, iid, rclass in chosen_items:
        if iid in session.mitigation_picks:
            continue
        item = session.item_by_id(iid)
        picks: list[MitigationCode] = []
        if rclass == RiskClass.can_delay_finish:
            picks = [
                MitigationCode.EARLY_SUBMITTAL,
                MitigationCode.EXPEDITE_FABRICATION,
                MitigationCode.ALTERNATE_PRODUCT,
            ]
        else:
            picks = [
                MitigationCode.PARALLEL_REVIEW_REQUEST,
                MitigationCode.ACCEPT_RISK_WITH_DECISION_DATE,
            ]
        session.mitigation_picks[iid] = picks
        for code in picks:
            sr10 = check_sr_10(
                iid,
                code,
                candidate_document_ids=item.candidate_document_ids if item else (),
                requirement_set_id=item.requirement_set_id if item else None,
            )
            session.rule_outcomes.append(sr10)

    return {"mitigated": len(chosen_items)}


_HEALTH_SPEC = PipelineSpec(
    phases={
        "schedule": (Step("run_schedule_phase", _code_schedule_phase),),
    }
)

_FULL_SPEC = PipelineSpec(
    phases={
        "schedule": (Step("run_schedule_phase", _code_schedule_phase),),
        "link": (Step("run_link_phase", _code_link_phase),),
        "evaluate": (Step("run_evaluate_phase", _code_evaluate_phase),),
        "mitigate": (Step("run_mitigate_phase", _code_mitigate_phase),),
    }
)

PIPELINES: dict[str, PipelineSpec] = {
    "schedule_risk.check_schedule_health": _HEALTH_SPEC,
    "schedule_risk.assess_delivery_risk": _FULL_SPEC,
    "schedule_risk.run_delivery_scenarios": _FULL_SPEC,
}
