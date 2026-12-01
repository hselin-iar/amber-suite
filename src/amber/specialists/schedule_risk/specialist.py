"""ScheduleDeliveryRisk specialist runtime subclassing BaseSpecialist (DOC3 §P.3.5)."""

from __future__ import annotations

import contextlib
from collections.abc import Mapping
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar, cast

from amber.core.agent import CoreOutcome, current_phase
from amber.core.contract.base import SpecialistId, StrictModel
from amber.core.contract.envelope import DependsOn, Envelope, Review
from amber.core.contract.finding import Finding
from amber.core.contract.tasks.schedule_risk import (
    DOMAIN_EVENTS,
    AssessDeliveryRiskTask,
    CheckScheduleHealthTask,
    DeliveryItem,
    HealthStatus,
    RiskClass,
    RunDeliveryScenariosTask,
    register_schedule_risk_decisions,
)
from amber.core.specialist import (
    BaseSpecialist,
    CorePlan,
    CoreUnit,
    Phase,
    RulePack,
    RunContext,
    ToolEntry,
    register_specialist,
)
from amber.core.store import ParentRef, Ref, Staleness, output_hash
from amber.core.tools import ToolSet
from amber.specialists.schedule_risk.adapters.registry import ScheduleReaderRegistry
from amber.specialists.schedule_risk.calcs import (
    make_computed_evidence,
    register_schedule_risk_calcs,
)
from amber.specialists.schedule_risk.config import (
    config_hash,
    load_clock_anchors,
    load_dcma_config,
    load_mitigation_table,
    load_rulepack,
    rulepack_value,
)
from amber.specialists.schedule_risk.domain.decision_date import latest_start_for
from amber.specialists.schedule_risk.domain.graph import find_cycles
from amber.specialists.schedule_risk.findings import FindingFactory
from amber.specialists.schedule_risk.handoffs import plan_handoffs
from amber.specialists.schedule_risk.ids import cycle_key
from amber.specialists.schedule_risk.models import ActualInput
from amber.specialists.schedule_risk.pipeline import PIPELINES
from amber.specialists.schedule_risk.rules import build_rule_pack
from amber.specialists.schedule_risk.rules.gates import check_sr_9
from amber.specialists.schedule_risk.rules.output_lint import check_sr_19
from amber.specialists.schedule_risk.session import ScheduleSession
from amber.specialists.schedule_risk.tools import build_toolset

__all__ = ["ScheduleRiskSpecialist", "default_config_root"]

DESC_HEALTH = (
    "Parse and validate a construction schedule (XER, MSPDI, PMXML, CSV, or MPP check), "
    "run pure-Python CPM + DCMA-01..14 + SR-4/11/12/18 health checks, and emit a health envelope."
)
DESC_ASSESS = (
    "Assess procurement delivery risk against a schedule: link items to activities, build "
    "procurement chains, compute need-by, P10/P50/P80, slack, finish effects, and mitigations."
)
DESC_SCENARIOS = (
    "Evaluate bidder or supplier delivery scenarios against the base project schedule, flagging "
    "missing clocks (SR-17), lead-time variance (SR-HO-2), and prequalification notices (SR-20)."
)

_HEALTH_TYPES = (
    "schedule_read",
    "schedule_health",
    "dcma_check",
    "procurement_check",
    "cpm_cross_check",
    "logic_cycle",
    "stale_input",
    "document_text_instruction",
)
_ASSESS_TYPES = (
    *_HEALTH_TYPES,
    "item_link",
    "item_unlinked",
    "procurement_chain",
    "need_by_date",
    "forecast_available",
    "slack_range",
    "finish_effect",
    "delivery_risk_class",
    "risk_analysis",
    "date_conflict",
    "mitigation_option",
)
_ALL_TYPES = (*_ASSESS_TYPES, "scenario_result")

_CONSEQUENTIAL_RAW_KEYS = frozenset(
    {
        "grant_time",
        "assign_responsibility",
        "liquidated_damages",
        "claim_entitlement",
        "rebaseline_to_on_time",
    }
)


def default_config_root() -> Path:
    """Locate `<repo>/config` relative to this module."""
    return Path(__file__).resolve().parents[4] / "config"


@register_specialist
class ScheduleRiskSpecialist(BaseSpecialist):
    """T1 Specialist: Schedule & Procurement Delivery Risk (`schedule_delivery_risk`)."""

    id: ClassVar[SpecialistId] = "schedule_delivery_risk"
    version = "1.0.0"
    DOMAIN_EVENTS = DOMAIN_EVENTS
    max_parallel_units = 4
    tools = {  # noqa: RUF012
        "schedule_risk.check_schedule_health": ToolEntry(
            task_model=CheckScheduleHealthTask,
            result_types=_HEALTH_TYPES,
            size_default="small",
            description=DESC_HEALTH,
        ),
        "schedule_risk.assess_delivery_risk": ToolEntry(
            task_model=AssessDeliveryRiskTask,
            result_types=_ASSESS_TYPES,
            size_default="medium",
            description=DESC_ASSESS,
        ),
        "schedule_risk.run_delivery_scenarios": ToolEntry(
            task_model=RunDeliveryScenariosTask,
            result_types=_ALL_TYPES,
            size_default="medium",
            description=DESC_SCENARIOS,
        ),
    }

    def __init__(
        self,
        *,
        config_root: Path | None = None,
        readers: ScheduleReaderRegistry | None = None,
    ) -> None:
        register_schedule_risk_decisions()
        register_schedule_risk_calcs()
        root = config_root or default_config_root()
        self._config_root = root
        self._rp_path = root / "rulepacks" / "schedule_risk.yaml"
        self._dcma_path = root / "schedule_risk" / "dcma_pam_200_1.yaml"
        self._mit_path = root / "schedule_risk" / "mitigation_table.yaml"
        self._anc_path = root / "schedule_risk" / "clock_anchors.yaml"
        self.cfg = load_rulepack(self._rp_path)
        self.dcma_cfg = load_dcma_config(self._dcma_path)
        self.mitigation_cfg = load_mitigation_table(self._mit_path)
        self.clock_anchors_cfg = load_clock_anchors(self._anc_path)
        self.readers = readers or ScheduleReaderRegistry()
        self._sessions: dict[str, ScheduleSession] = {}

    def toolset(self, ctx: RunContext) -> ToolSet:
        phase = current_phase()
        session = self._sessions.get(ctx.run_id)
        if session is None:
            return ToolSet.empty()
        if phase is None:
            return build_toolset(session, phase_name=None, include_shared=False)
        if phase.toolset_phase in ("schedule", "evaluate"):
            return ToolSet.empty()
        return build_toolset(
            session,
            phase_name=phase.toolset_phase,
            include_shared=(phase.toolset_phase == "link"),
        )

    def pipeline(self, tool: str):
        if tool not in PIPELINES:
            raise KeyError(f"no pipeline registered for {tool!r}")
        return PIPELINES[tool]

    def rules(self) -> RulePack:
        return build_rule_pack(self.cfg)

    def pre_validate(self, raw_task: dict[str, Any], ctx: RunContext) -> Envelope | None:
        raw_bad_keys = sorted(k for k in raw_task if k in _CONSEQUENTIAL_RAW_KEYS)
        if raw_bad_keys:
            return self.policy_blocked(
                ctx,
                f"Consequential/forensic request key refused by SR-9: {raw_bad_keys[0]}",
                field=raw_bad_keys[0],
            )
        texts: list[str] = []
        for _k, v in raw_task.items():
            if isinstance(v, str):
                texts.append(v)
        for item in raw_task.get("items") or ():
            if isinstance(item, Mapping):
                item_map = cast(Mapping[str, Any], item)
                desc = item_map.get("description")
                if isinstance(desc, str):
                    texts.append(desc)
        sr9 = check_sr_9(" ".join(texts), self.cfg)
        if sr9.status_floor == "blocked":
            return self.policy_blocked(ctx, "Consequential/forensic terms refused by SR-9")
        return None

    async def pre_core(
        self, tool: str, task: StrictModel, ctx: RunContext
    ) -> ScheduleSession | Envelope:
        if isinstance(task, AssessDeliveryRiskTask):
            items = list(task.items)
            scenarios = []
        elif isinstance(task, RunDeliveryScenariosTask):
            scenarios = list(task.scenarios)
            items = list(task.items)
            if not items:
                seen_ids: list[str] = []
                for sc in scenarios:
                    if sc.item_id not in seen_ids:
                        seen_ids.append(sc.item_id)
                items = [DeliveryItem(item_id=iid) for iid in seen_ids]
        else:
            items = []
            scenarios = []

        session = ScheduleSession(
            run_id=ctx.run_id,
            request_id=ctx.request.request_id,
            tool=tool,
            task=task,
            cfg=self.cfg,
            dcma_cfg=self.dcma_cfg,
            mitigation_cfg=self.mitigation_cfg,
            clock_anchors_cfg=self.clock_anchors_cfg,
            readers=self.readers,
            items=items,
            scenarios=scenarios,
            package_need_by=getattr(task, "need_by_date", None),
            project_selector=getattr(task, "xer_project_selector", None),
            project_finish_override=getattr(task, "project_finish_activity_ref", None),
        )
        for nb in getattr(task, "need_by_override", ()):
            session.need_by_overrides[nb.item_id] = (nb.date, nb.evidence_id)
        for it in items:
            if it.actual_dates:
                amap = session.actuals_by_item.setdefault(it.item_id, {})
                for ad in it.actual_dates:
                    amap[ad.event] = ActualInput(
                        event=ad.event, date=ad.date, evidence_id=ad.evidence_id
                    )

        # Record config dependencies
        for ref_id, path in (
            ("schedule_risk:dcma_pam_200_1", self._dcma_path),
            ("schedule_risk:mitigation_table", self._mit_path),
            ("schedule_risk:clock_anchors", self._anc_path),
        ):
            session.record_dependency(
                DependsOn(
                    ref_id=ref_id, kind="config", version=None, content_hash=config_hash(path)
                )
            )

        # Resolve schedule document id & path
        req_doc_id = getattr(task, "schedule_document_id", None)
        if req_doc_id is None:
            candidates: list[str] = []
            for did in ctx.request.document_ids:
                try:
                    rec = ctx.docs.document(did)
                    if rec.scope_id in ctx.scope_ids and rec.doc_type == "schedule":
                        candidates.append(did)
                except Exception:
                    continue
            if len(candidates) == 1:
                req_doc_id = candidates[0]
            elif len(candidates) > 1:
                session.parse_error = (
                    f"Multiple schedule documents in scope: {', '.join(candidates)}"
                )
            elif len(ctx.request.document_ids) == 1:
                req_doc_id = ctx.request.document_ids[0]

        if req_doc_id is not None:
            session.schedule_document_id = req_doc_id
            try:
                rec = ctx.docs.document(req_doc_id)
                session.document_version_hash = rec.document_version_hash
                session.schedule_source_path = Path(ctx.docs.open_original(req_doc_id))
            except Exception as exc:
                session.parse_error = f"Unable to open schedule {req_doc_id}: {exc}"

        self._sessions[ctx.run_id] = session
        return session

    def plan_core(self, ctx: RunContext) -> CorePlan:
        if ctx.tool == "schedule_risk.check_schedule_health":
            return CorePlan(
                phases=[
                    Phase(
                        name="schedule",
                        toolset_phase="schedule",
                        prompt_ids=[],
                        budget_share=Decimal("1"),
                        per_unit=False,
                    )
                ]
            )

        session = self._sessions.get(ctx.run_id)
        items = session.items if session else []
        units: list[CoreUnit] | None = None
        use_per_unit = ctx.size in ("medium", "large") and len(items) > 0
        if use_per_unit:
            share = max(Decimal("0.01"), Decimal("0.55") / Decimal(len(items)))
            units = []
            for it in items:
                units.append(
                    CoreUnit(
                        unit_id=it.item_id,
                        scope_ids=ctx.scope_ids,
                        sub_budget=ctx.budget.child(share=min(Decimal("1"), share)),
                    )
                )

        return CorePlan(
            phases=[
                Phase(
                    name="schedule",
                    toolset_phase="schedule",
                    prompt_ids=[],
                    budget_share=Decimal("0.05"),
                    per_unit=False,
                ),
                Phase(
                    name="link",
                    toolset_phase="link",
                    prompt_ids=["sr_plan", "sr_link", "sr_supersede"],
                    budget_share=Decimal("0.55"),
                    per_unit=use_per_unit,
                    guard="schedule_usable",
                ),
                Phase(
                    name="evaluate",
                    toolset_phase="evaluate",
                    prompt_ids=[],
                    budget_share=Decimal("0.05"),
                    per_unit=False,
                    guard="schedule_usable",
                ),
                Phase(
                    name="mitigate",
                    toolset_phase="mitigate",
                    prompt_ids=["sr_mitigate", "sr_questions"],
                    budget_share=Decimal("0.35"),
                    per_unit=False,
                    guard="should_mitigate",
                ),
            ],
            units=units,
        )

    async def post_core(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> CoreOutcome:
        session = outcome.data
        if not isinstance(session, ScheduleSession):
            return outcome

        factory = FindingFactory()
        model = session.primary_model()
        base = session.base_cpm()
        findings: list[Finding] = []
        ev_map: dict[str, Any] = dict(outcome.evidence)

        def _cite_calc(
            *,
            expr_id: str,
            comp_id: str,
            subject: str,
            value: Any,
            field_name: str,
            params: Mapping[str, Any],
            unit: str | None = None,
        ) -> tuple[list[str], dict[str, list[str]]]:
            ev = make_computed_evidence(
                expr_id=expr_id,
                computation_id=comp_id,
                subject=subject,
                value=value,
                unit=unit,
                params=params,
            )
            ev_map[ev.evidence_id] = ev
            return [ev.evidence_id], {field_name: [ev.evidence_id]}

        if model is not None:
            doc_id = model.document_id
            comp_id = base.computation_id if base else model.schedule_version_id
            common_conf = {
                "reader_agreement": model.reader_agreement,
                "method": "sr_code_extraction",
            }
            sr16_cap = any(
                r.rule_id == "SR-16" and r.metadata.get("cap_band") == "medium"
                for r in session.rule_outcomes
            )

            eids, efor = _cite_calc(
                expr_id="sr.cpm.v1",
                comp_id=comp_id,
                subject=f"{doc_id}:data_date",
                value=model.data_date.isoformat(),
                field_name="data_date",
                params={"value": model.data_date.isoformat()},
            )
            findings.append(
                factory.build(
                    "schedule_read",
                    {
                        "schedule_version_id": model.schedule_version_id,
                        "activity_count": len(model.activities),
                        "relationship_count": len(model.relationships),
                        "calendar_count": len(model.calendars),
                        "data_date": model.data_date.isoformat(),
                        "format": model.format,
                        "reader": model.reader,
                        "mpxj_version": model.mpxj_version,
                        "lag_calendar_setting": model.lag_calendar.value,
                        "progressed_activities_setting": model.progressed_mode.value,
                        "total_float_mode": model.total_float_mode.value,
                        "baseline_present": model.baseline_present,
                        "project_short_name": model.project_short_name,
                        "project_finish_ref": model.project_finish_ref,
                        "parse_warnings": list(model.parse_warnings),
                        "reader_agreement": model.reader_agreement,
                    },
                    statement=(
                        f"Schedule {doc_id} read ({len(model.activities)} activities, "
                        f"{len(model.relationships)} rels, data date {model.data_date})."
                    ),
                    evidence_ids=eids,
                    evidence_for=efor,
                    confidence_inputs=common_conf,
                    schedule_document_id=doc_id,
                )
            )

            # Logic cycles
            for cyc in find_cycles(model.relationships):
                ckey = cycle_key(cyc)
                eids, efor = _cite_calc(
                    expr_id="sr.cpm.v1",
                    comp_id=comp_id,
                    subject=f"cycle:{ckey}",
                    value=ckey,
                    field_name="cycle_key",
                    params={"value": ckey},
                )
                findings.append(
                    factory.build(
                        "logic_cycle",
                        {"cycle_activity_refs": list(cyc), "cycle_key": ckey},
                        statement=f"Logic cycle {ckey} detected across {len(cyc)} activities.",
                        evidence_ids=eids,
                        evidence_for=efor,
                        schedule_document_id=doc_id,
                    )
                )

            # Schedule health & DCMA checks
            if session.health_result is not None:
                h = session.health_result
                eids, efor = _cite_calc(
                    expr_id="sr.cpm.v1",
                    comp_id=comp_id,
                    subject=f"health:{doc_id}",
                    value=h.health_status.value,
                    field_name="health_status",
                    params={"value": h.health_status.value},
                )
                findings.append(
                    factory.build(
                        "schedule_health",
                        {
                            "health_status": h.health_status.value,
                            "flagged_check_ids": list(h.flagged_check_ids),
                            "restrict_reasons": list(h.restrict_reasons),
                            "schedule_version_id": model.schedule_version_id,
                            "data_date": model.data_date.isoformat(),
                        },
                        statement=f"Schedule health is {h.health_status.value}.",
                        evidence_ids=eids,
                        evidence_for=efor,
                        severity="blocking"
                        if h.health_status == HealthStatus.unusable
                        else ("review" if h.health_status == HealthStatus.restricted else "info"),
                        confidence_inputs=common_conf,
                        schedule_document_id=doc_id,
                    )
                )
                flagged_dcma = set(h.flagged_check_ids)
                for mr in h.checks:
                    nn = mr.check_id.split("-")[1] if "-" in mr.check_id else "01"
                    expr_id = f"sr.dcma.{nn}.v1"
                    t_cfg = session.dcma_cfg.dcma.get(mr.check_id)
                    thresh = t_cfg.threshold if t_cfg else None
                    result_code = (
                        "skipped"
                        if mr.skip_reason
                        else ("flag" if mr.check_id in flagged_dcma else "pass")
                    )
                    eids, efor = _cite_calc(
                        expr_id=expr_id,
                        comp_id=comp_id,
                        subject=f"{doc_id}:{mr.check_id}",
                        value=mr.check_id,
                        field_name="check_id",
                        params={"value": mr.check_id},
                    )
                    findings.append(
                        factory.build(
                            "dcma_check",
                            {
                                "check_id": mr.check_id,
                                "metric_value": mr.value,
                                "threshold": thresh,
                                "flagged": mr.check_id in flagged_dcma,
                                "count": mr.count,
                                "denominator": mr.denominator,
                                "activity_refs": list(mr.refs[:20]),
                                "result": result_code,
                                "skip_reason": mr.skip_reason,
                            },
                            statement=f"{mr.check_id} result {result_code} (metric {mr.value}).",
                            evidence_ids=eids,
                            evidence_for=efor,
                            severity="review" if result_code == "flag" else "info",
                            confidence_inputs=common_conf,
                            schedule_document_id=doc_id,
                        )
                    )

            # CPM cross-check
            if session.crosscheck_outcome and session.crosscheck_outcome.findings:
                _, cc_payload = session.crosscheck_outcome.findings[0]
                eids, efor = _cite_calc(
                    expr_id="sr.cpm.v1",
                    comp_id=comp_id,
                    subject=f"crosscheck:{doc_id}",
                    value=int(cc_payload["max_abs_diff_working_days"]),
                    field_name="max_abs_diff_working_days",
                    params={"value": int(cc_payload["max_abs_diff_working_days"])},
                )
                findings.append(
                    factory.build(
                        "cpm_cross_check",
                        {
                            "max_abs_diff_working_days": cc_payload["max_abs_diff_working_days"],
                            "mismatched_activity_refs": cc_payload["mismatched_activity_refs"],
                            "reference": cc_payload["reference"],
                            "computation_id": cc_payload["computation_id"],
                            "reference_computation_id": cc_payload["reference_computation_id"],
                            "compared_count": cc_payload["compared_count"],
                        },
                        statement=(
                            f"CPM cross-check vs {cc_payload['reference']}: max diff "
                            f"{cc_payload['max_abs_diff_working_days']} wd."
                        ),
                        evidence_ids=eids,
                        evidence_for=efor,
                        severity="review"
                        if session.crosscheck_outcome.metadata.get("flagged")
                        else "info",
                        schedule_document_id=doc_id,
                    )
                )

            # SR-18 & SR-2 findings from rule outcomes
            for ro in session.rule_outcomes:
                for ftype, rpayload in ro.findings:
                    if ftype == "document_text_instruction":
                        eids, efor = _cite_calc(
                            expr_id="sr.cpm.v1",
                            comp_id=comp_id,
                            subject=f"sr18:{rpayload.get('activity_ref')}:{rpayload.get('field')}",
                            value=str(rpayload["document_id"]),
                            field_name="document_id",
                            params={"value": str(rpayload["document_id"])},
                        )
                        with contextlib.suppress(ValueError):
                            findings.append(
                                factory.build(
                                    "document_text_instruction",
                                    rpayload,
                                    statement=(
                                        f"Instruction-like text flagged in "
                                        f"{rpayload.get('activity_ref')} ({rpayload['field']})."
                                    ),
                                    evidence_ids=eids,
                                    evidence_for=efor,
                                    schedule_document_id=doc_id,
                                )
                            )
                    elif ftype == "stale_input":
                        eids, efor = _cite_calc(
                            expr_id="sr.cpm.v1",
                            comp_id=comp_id,
                            subject=f"stale:{rpayload['input_ref']}",
                            value=str(rpayload["input_ref"]),
                            field_name="input_ref",
                            params={"value": str(rpayload["input_ref"])},
                        )
                        with contextlib.suppress(ValueError):
                            findings.append(
                                factory.build(
                                    "stale_input",
                                    rpayload,
                                    statement=(
                                        f"Input {rpayload['input_ref']} is stale "
                                        f"({rpayload['age_days']}d > {rpayload['limit_days']}d)."
                                    ),
                                    evidence_ids=eids,
                                    evidence_for=efor,
                                    schedule_document_id=doc_id,
                                )
                            )

            # Item-level findings for assess & scenarios
            if tool != "schedule_risk.check_schedule_health":
                # Emit PC check findings (deduped across run by check_id)
                pc_seen: set[str] = set()
                for ro in session.rule_outcomes:
                    for ftype, rpayload in ro.findings:
                        if ftype == "procurement_check":
                            cid = str(rpayload["check_id"])
                            if cid in pc_seen:
                                continue
                            pc_seen.add(cid)
                            nn = cid.split("-")[1] if "-" in cid else "01"
                            eids, efor = _cite_calc(
                                expr_id=f"sr.pc.{nn}.v1",
                                comp_id=comp_id,
                                subject=f"{doc_id}:{cid}",
                                value=cid,
                                field_name="check_id",
                                params={"value": cid},
                            )
                            findings.append(
                                factory.build(
                                    "procurement_check",
                                    rpayload,
                                    statement=f"{cid} result {rpayload.get('result', 'pass')}.",
                                    evidence_ids=eids,
                                    evidence_for=efor,
                                    severity="review" if rpayload.get("flagged") else "info",
                                    schedule_document_id=doc_id,
                                )
                            )

                for item in session.items:
                    iid = item.item_id
                    lset = session.link_sets.get(iid)
                    if lset and lset.links_by_stage:
                        for stage, lnk in sorted(
                            lset.links_by_stage.items(), key=lambda x: x[0].value
                        ):
                            eids, efor = _cite_calc(
                                expr_id="sr.cpm.v1",
                                comp_id=comp_id,
                                subject=f"link:{iid}:{stage.value}",
                                value=lnk.activity_ref,
                                field_name="activity_ref",
                                params={"value": lnk.activity_ref},
                            )
                            findings.append(
                                factory.build(
                                    "item_link",
                                    {
                                        "item_id": iid,
                                        "activity_ref": lnk.activity_ref,
                                        "chain_stage": stage.value,
                                        "link_basis": lnk.link_basis.value,
                                        "link_status": lnk.link_status.value,
                                        "alternate_activity_refs": list(
                                            lnk.alternate_activity_refs
                                        ),
                                        "agreement": lnk.agreement,
                                        "decision_ref": lnk.decision_ref,
                                    },
                                    statement=(
                                        f"Item {iid} stage {stage.value} linked to "
                                        f"{lnk.activity_ref} ({lnk.link_basis.value})."
                                    ),
                                    evidence_ids=eids,
                                    evidence_for=efor,
                                    confidence_inputs={
                                        "link_basis": lnk.link_basis.value,
                                        "link_status": lnk.link_status.value,
                                    },
                                    schedule_document_id=doc_id,
                                )
                            )
                    elif lset and lset.unlinked_reason:
                        eids, efor = _cite_calc(
                            expr_id="sr.cpm.v1",
                            comp_id=comp_id,
                            subject=f"unlinked:{iid}",
                            value=iid,
                            field_name="item_id",
                            params={"value": iid},
                        )
                        findings.append(
                            factory.build(
                                "item_unlinked",
                                {
                                    "item_id": iid,
                                    "candidates": [
                                        {
                                            "activity_ref": c.activity_ref,
                                            "score": c.score,
                                            "basis": c.basis.value,
                                        }
                                        for c in lset.candidates[:5]
                                    ],
                                    "reason": lset.unlinked_reason,
                                    "chain_stage": "DELIVER",
                                },
                                statement=f"Item {iid} is unlinked ({lset.unlinked_reason}).",
                                evidence_ids=eids,
                                evidence_for=efor,
                                confidence_inputs={"sr16_cap": sr16_cap},
                                schedule_document_id=doc_id,
                            )
                        )

                    chain = session.chains.get(iid)
                    if chain is not None:
                        eids, efor = _cite_calc(
                            expr_id="sr.avail.v1",
                            comp_id=comp_id,
                            subject=f"chain:{iid}",
                            value=iid,
                            field_name="item_id",
                            params={"value": iid},
                        )
                        findings.append(
                            factory.build(
                                "procurement_chain",
                                {
                                    "item_id": iid,
                                    "stages": [s.model_dump(mode="json") for s in chain.stages],
                                    "gaps": [g.value for g in chain.gaps],
                                    "lead_time_result_id": chain.lead_time_result_id,
                                    "lead_time_finding_id": chain.lead_time_finding_id,
                                    "milestone_pair": (
                                        chain.milestone_pair.model_dump(mode="json")
                                        if chain.milestone_pair
                                        else None
                                    ),
                                    "single_bar": chain.single_bar,
                                },
                                statement=(
                                    f"Procurement chain built for {iid} ({len(chain.stages)})."
                                ),
                                evidence_ids=eids,
                                evidence_for=efor,
                                confidence_inputs={
                                    "single_bar": chain.single_bar,
                                    "sr16_cap": sr16_cap,
                                },
                                schedule_document_id=doc_id,
                            )
                        )

                    ev = session.evaluations.get((iid, None))
                    dec = session.decisions.get((iid, None))
                    if ev is not None and dec is not None:
                        if ev.need_by is not None and ev.controlling_activity_ref is not None:
                            basis_nb = (
                                "override"
                                if iid in session.need_by_overrides
                                else (
                                    "set_late_start"
                                    if chain is not None
                                    and any(
                                        r.stage.value == "SET" and r.activity_ref
                                        for r in chain.stages
                                    )
                                    else "deliver_late_finish"
                                )
                            )
                            eids, efor = _cite_calc(
                                expr_id="sr.need_by.v1",
                                comp_id=comp_id,
                                subject=f"need_by:{iid}",
                                value=ev.need_by.isoformat(),
                                field_name="need_by_date",
                                params={"value": ev.need_by.isoformat()},
                            )
                            findings.append(
                                factory.build(
                                    "need_by_date",
                                    {
                                        "item_id": iid,
                                        "need_by_date": ev.need_by.isoformat(),
                                        "controlling_activity_ref": ev.controlling_activity_ref,
                                        "total_float_working_days": ev.total_float_wd or 0,
                                        "basis": basis_nb,
                                        "schedule_version_id": model.schedule_version_id,
                                        "data_date": model.data_date.isoformat(),
                                        "computation_id": comp_id,
                                    },
                                    statement=(
                                        f"Item {iid} need-by date is {ev.need_by.isoformat()} "
                                        f"via {ev.controlling_activity_ref}."
                                    ),
                                    evidence_ids=eids,
                                    evidence_for=efor,
                                    confidence_inputs={"sr16_cap": sr16_cap},
                                    schedule_document_id=doc_id,
                                )
                            )

                        lt = session.choose_lead_time(iid)
                        if ev.avail_p50 is not None and ev.avail_p80 is not None:
                            eids, efor = _cite_calc(
                                expr_id="sr.avail.v1",
                                comp_id=comp_id,
                                subject=f"avail:{iid}",
                                value=ev.avail_p50.isoformat(),
                                field_name="p50_date",
                                params={"value": ev.avail_p50.isoformat()},
                            )
                            findings.append(
                                factory.build(
                                    "forecast_available",
                                    {
                                        "item_id": iid,
                                        "p10_date": ev.avail_p10.isoformat()
                                        if ev.avail_p10
                                        else None,
                                        "p50_date": ev.avail_p50.isoformat(),
                                        "p80_date": ev.avail_p80.isoformat(),
                                        "basis": ev.basis,
                                        "commitment_status": "prediction_not_commitment",
                                        "column_basis": "percentile",
                                        "p10_days": lt.p10_days if lt else None,
                                        "p50_days": lt.p50_days if lt else None,
                                        "p80_days": lt.p80_days if lt else None,
                                        "milestone_pair": (
                                            lt.milestone_pair.model_dump(mode="json")
                                            if lt
                                            else None
                                        ),
                                        "lead_time_result_id": lt.result_id if lt else None,
                                        "rr_probability": ev.rr.probability if ev.rr else None,
                                        "rr_basis": ev.rr.basis if ev.rr else None,
                                        "extra_cycle_calendar_days": (
                                            ev.rr.extra_cycle_calendar_days if ev.rr else None
                                        ),
                                        "deterministic": ev.deterministic,
                                    },
                                    statement=(
                                        f"Forecast availability for {iid} "
                                        "(prediction, not commitment): "
                                        f"P50 {ev.avail_p50.isoformat()}, "
                                        f"P80 {ev.avail_p80.isoformat()}."
                                    ),
                                    evidence_ids=eids,
                                    evidence_for=efor,
                                    confidence_inputs={
                                        "p10_days": lt.p10_days if lt else None,
                                        "p50_days": lt.p50_days if lt else None,
                                        "p80_days": lt.p80_days if lt else None,
                                        "input_bands": [lt.evidence_confidence_band] if lt else [],
                                        "sr16_cap": sr16_cap,
                                    },
                                    schedule_document_id=doc_id,
                                )
                            )

                        if ev.slack_p50_wd is not None and ev.slack_p80_wd is not None:
                            eids, efor = _cite_calc(
                                expr_id="sr.slack.v1",
                                comp_id=comp_id,
                                subject=f"slack:{iid}",
                                value=ev.slack_p50_wd,
                                field_name="slack_p50_working_days",
                                params={"value": ev.slack_p50_wd},
                            )
                            findings.append(
                                factory.build(
                                    "slack_range",
                                    {
                                        "item_id": iid,
                                        "slack_p50_working_days": ev.slack_p50_wd,
                                        "slack_p80_working_days": ev.slack_p80_wd,
                                    },
                                    statement=(
                                        f"Item {iid} slack is {ev.slack_p50_wd} wd (P50) / "
                                        f"{ev.slack_p80_wd} wd (P80)."
                                    ),
                                    evidence_ids=eids,
                                    evidence_for=efor,
                                    confidence_inputs={"sr16_cap": sr16_cap},
                                    schedule_document_id=doc_id,
                                )
                            )

                        if ev.shift_p50_wd is not None or ev.shift_p80_wd is not None:
                            perc = (
                                "p80" if (ev.shift_p80_wd or 0) > (ev.shift_p50_wd or 0) else "p50"
                            )
                            shift_val = (
                                (ev.shift_p80_wd or 0) if perc == "p80" else (ev.shift_p50_wd or 0)
                            )
                            fe_cid = ev.computation_ids[-1] if ev.computation_ids else comp_id
                            eids, efor = _cite_calc(
                                expr_id="sr.finish_effect.v1",
                                comp_id=fe_cid,
                                subject=f"finish_effect:{iid}:{perc}",
                                value=shift_val,
                                field_name="finish_shift_working_days",
                                params={"value": shift_val},
                            )
                            dpath = (
                                list(base.driving_paths[ev.controlling_activity_ref][0][:40])
                                if (
                                    base
                                    and ev.controlling_activity_ref
                                    and ev.controlling_activity_ref in base.driving_paths
                                )
                                else []
                            )
                            findings.append(
                                factory.build(
                                    "finish_effect",
                                    {
                                        "item_id": iid,
                                        "delay_inserted_working_days": (
                                            (ev.delay_p80_wd if perc == "p80" else ev.delay_p50_wd)
                                            or 0
                                        ),
                                        "finish_shift_working_days": shift_val,
                                        "percentile": perc,
                                        "driving_path_activity_refs": dpath,
                                        "computation_id": fe_cid,
                                        "base_computation_id": comp_id,
                                    },
                                    statement=(
                                        f"Finish shift effect for {iid} ({perc}) is {shift_val} wd."
                                    ),
                                    evidence_ids=eids,
                                    evidence_for=efor,
                                    confidence_inputs={"sr16_cap": sr16_cap},
                                    schedule_document_id=doc_id,
                                )
                            )

                        dec_date = (
                            latest_start_for(model, base, chain, ev, session.cfg)
                            if (base and chain)
                            else None
                        )
                        eids, efor = _cite_calc(
                            expr_id="sr.slack.v1",
                            comp_id=comp_id,
                            subject=f"class:{iid}",
                            value=dec.risk_class.value,
                            field_name="risk_class",
                            params={"value": dec.risk_class.value},
                        )
                        findings.append(
                            factory.build(
                                "delivery_risk_class",
                                {
                                    "item_id": iid,
                                    "risk_class": dec.risk_class.value,
                                    "rule_ids": list(dec.rule_ids),
                                    "decision_date": dec_date.isoformat() if dec_date else None,
                                    "decision_note": "indicative_stale_inputs"
                                    if session.is_indicative
                                    else None,
                                    "held_class": dec.held_class.value if dec.held_class else None,
                                    "withheld_by": dec.withheld_by,
                                },
                                statement=(
                                    f"Item {iid} classified as {dec.risk_class.value} "
                                    f"(rules {', '.join(dec.rule_ids)})."
                                ),
                                evidence_ids=eids,
                                evidence_for=efor,
                                severity="review"
                                if dec.risk_class in (RiskClass.watch, RiskClass.can_delay_finish)
                                else "info",
                                confidence_inputs={"sr16_cap": sr16_cap},
                                schedule_document_id=doc_id,
                            )
                        )

                    for mcode in session.mitigation_picks.get(iid, ()):
                        mt_entry = session.mitigation_cfg.options.get(mcode)
                        tradeoffs = (
                            list(mt_entry.tradeoffs[:3])
                            if mt_entry
                            else ["Requires procurement and engineering coordination"]
                        )
                        owner_role = mt_entry.owner_role if mt_entry else "procurement_manager"
                        req_comp = mt_entry.requires_compliance_check if mt_entry else False
                        eids, efor = _cite_calc(
                            expr_id="sr.finish_effect.v1",
                            comp_id=comp_id,
                            subject=f"mit:{iid}:{mcode.value}",
                            value=mcode.value,
                            field_name="option_code",
                            params={"value": mcode.value},
                        )
                        findings.append(
                            factory.build(
                                "mitigation_option",
                                {
                                    "item_id": iid,
                                    "option_code": mcode.value,
                                    "expected_effect_working_days": None,
                                    "tradeoffs": tradeoffs,
                                    "owner_role": owner_role,
                                    "requires_compliance_check": req_comp,
                                    "requires_human_decision": True,
                                    "what_if_computation_id": None,
                                },
                                statement=(
                                    f"Mitigation option {mcode.value} identified for {iid}; "
                                    "requires human decision."
                                ),
                                evidence_ids=eids,
                                evidence_for=efor,
                                schedule_document_id=doc_id,
                            )
                        )

                # Scenarios
                for sc in session.scenarios:
                    ev_sc = session.evaluations.get((sc.item_id, sc.scenario_label))
                    dec_sc = session.decisions.get((sc.item_id, sc.scenario_label))
                    if ev_sc is None or dec_sc is None:
                        continue
                    clk = sc.delivery_clock_start or "UNKNOWN"
                    pq = session.prequal_views.get(sc.company_id) if sc.company_id else None
                    eids, efor = _cite_calc(
                        expr_id="sr.finish_effect.v1",
                        comp_id=ev_sc.computation_ids[-1] if ev_sc.computation_ids else comp_id,
                        subject=f"scenario:{sc.scenario_label}:{sc.item_id}:{clk}",
                        value=dec_sc.risk_class.value,
                        field_name="risk_class",
                        params={"value": dec_sc.risk_class.value},
                    )
                    findings.append(
                        factory.build(
                            "scenario_result",
                            {
                                "scenario_label": sc.scenario_label,
                                "item_id": sc.item_id,
                                "risk_class": dec_sc.risk_class.value,
                                "delivery_evidence_id": sc.delivery_evidence_id,
                                "finish_shift_p50_wd": ev_sc.shift_p50_wd,
                                "finish_shift_p80_wd": ev_sc.shift_p80_wd,
                                "clock_start_used": clk,
                                "clock_variant": "stated",
                                "column_basis": "claim_range",
                                "need_by_date": ev_sc.need_by.isoformat()
                                if ev_sc.need_by
                                else None,
                                "avail_p50_date": ev_sc.avail_p50.isoformat()
                                if ev_sc.avail_p50
                                else None,
                                "avail_p80_date": ev_sc.avail_p80.isoformat()
                                if ev_sc.avail_p80
                                else None,
                                "company_id": sc.company_id,
                                "prequal_screen_result": pq.screen_result if pq else None,
                                "prequal_valid_until": pq.valid_until.isoformat()
                                if (pq and pq.valid_until)
                                else None,
                                "prequal_notice_finding_ids": [
                                    n.finding_id for n in pq.expiry_notices
                                ]
                                if pq
                                else [],
                                "rule_ids": list(dec_sc.rule_ids),
                            },
                            statement=(
                                f"Scenario {sc.scenario_label} for {sc.item_id}: "
                                f"{dec_sc.risk_class.value}."
                            ),
                            evidence_ids=eids,
                            evidence_for=efor,
                            severity="review"
                            if dec_sc.risk_class in (RiskClass.watch, RiskClass.can_delay_finish)
                            else "info",
                            schedule_document_id=doc_id,
                        )
                    )

                # SRA summary
                if session.sra_summary is not None:
                    sra = session.sra_summary
                    eids, efor = _cite_calc(
                        expr_id="sr.sra.v1",
                        comp_id=sra.computation_id,
                        subject=f"sra:{doc_id}",
                        value=sra.finish_p80_date.isoformat(),
                        field_name="finish_p80_date",
                        params={"value": sra.finish_p80_date.isoformat()},
                    )
                    findings.append(
                        factory.build(
                            "risk_analysis",
                            {
                                "finish_p50_date": sra.finish_p50_date.isoformat(),
                                "finish_p80_date": sra.finish_p80_date.isoformat(),
                                "iterations": sra.iterations,
                                "seed": sra.seed,
                                "criticality_index": {
                                    k: str(v) for k, v in sra.criticality_index.items()
                                },
                                "sensitivity_delta_p80_wd": sra.sensitivity_delta_p80_wd,
                                "shape_sensitive": sra.shape_sensitive,
                                "computation_id": sra.computation_id,
                            },
                            statement=(
                                f"Monte Carlo SRA ({sra.iterations} iterations): "
                                f"finish P50 {sra.finish_p50_date.isoformat()}, "
                                f"P80 {sra.finish_p80_date.isoformat()}."
                            ),
                            evidence_ids=eids,
                            evidence_for=efor,
                            confidence_inputs={
                                "finish_p50_date": sra.finish_p50_date,
                                "finish_p80_date": sra.finish_p80_date,
                                "data_date": model.data_date,
                                "shape_sensitive": sra.shape_sensitive,
                            },
                            schedule_document_id=doc_id,
                        )
                    )

        outcome.findings = findings
        outcome.evidence.update(ev_map)
        session.built_findings = findings

        # Handoff planning (fail-closed -> open items)
        if tool != "schedule_risk.check_schedule_health":
            need_by_by_item = {
                item.item_id: (
                    session.evaluations[(item.item_id, None)].need_by
                    if (item.item_id, None) in session.evaluations
                    else None
                )
                for item in session.items
            }
            ho_plan = plan_handoffs(
                mode=ctx.mode,
                size=ctx.size,
                items=session.items,
                links_by_item=session.link_sets,
                lead_times_by_item={k: v[0] for k, v in session.lead_times.items() if v},
                stale_lt_result_ids=session.stale_lt_result_ids,
                compliance_missing_long_lead=session.compliance_missing_long_lead,
                need_by_by_item=need_by_by_item,
                register_rows=session.register_rows,
                findings=findings,
                scenarios=session.scenarios,
                quote_doc_by_evidence=session.quote_docs_by_evidence,
                mitigation_options_by_item=session.mitigation_picks,
                rulepack=session.cfg,
            )
            outcome.handoff_requests.extend(ho_plan.handoff_requests)
            outcome.open_items.extend(ho_plan.open_items)

        await _record_sr_staleness(session, findings, ctx)
        return outcome

    def assemble(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> Envelope:
        session = outcome.data if isinstance(outcome.data, ScheduleSession) else None
        raw_summary = (
            f"{self.id}: {len(outcome.findings)} finding(s), "
            f"{len(outcome.open_items)} open item(s); status {outcome.status}."
        )
        linted_summary = check_sr_19(raw_summary, self.cfg, location="summary").cleaned_text
        outcome.summary = linted_summary

        env = self._envelope(ctx, outcome, status=outcome.status, safe_depends=True)

        needs_review = env.status == "needs_human" or any(
            f.severity in ("review", "blocking") for f in outcome.findings
        )
        reason_codes = sorted({c.check_id for c in outcome.checks_run if c.result == "fail"})
        review = Review(
            status="REQUIRED" if needs_review else "NOT_REQUIRED",
            reviewer_role="scheduler" if needs_review else None,
            reason_codes=reason_codes,
        )

        model = session.primary_model() if session else None
        as_of = model.data_date if model else ctx.clock.today()
        stale_days = int(rulepack_value(self.cfg, "stale_after_days", default=30))
        valid_until = as_of + timedelta(days=stale_days)
        if session:
            for lt_list in session.lead_times.values():
                for lt in lt_list:
                    if lt.valid_until < valid_until:
                        valid_until = lt.valid_until

        deps = list(env.depends_on)
        seen_deps = {(d.kind, d.ref_id) for d in deps}
        if session:
            for d in session.depends_on:
                if (d.kind, d.ref_id) not in seen_deps:
                    seen_deps.add((d.kind, d.ref_id))
                    deps.append(d)

        return env.model_copy(
            update={
                "review": review,
                "as_of": as_of,
                "valid_until": valid_until,
                "depends_on": deps,
            }
        )


async def _record_sr_staleness(
    session: ScheduleSession,
    findings: list[Finding],
    ctx: RunContext,
) -> None:
    """Record per-item and per-scenario Staleness edges when a real StoreHandle is attached."""
    store_obj = cast("Any", getattr(ctx, "store", None))
    if store_obj is None:
        return
    try:
        st = store_obj.repo(Staleness)
    except (AttributeError, TypeError, NotImplementedError):
        return

    model = session.primary_model()
    doc_parents: list[ParentRef] = []
    if model is not None:
        doc_parents.append(
            ParentRef(
                id=model.document_id,
                kind="document",
                hash=model.document_version_hash,
            )
        )
    rp_hash = ctx.rulepack.hash
    dcma_hash = ctx.rulepack.hash
    item_by_id = {it.item_id: it for it in session.items}
    class_finding_by_item: dict[str, Finding] = {}
    for f in findings:
        if f.type == "delivery_risk_class" and isinstance(f.payload.get("item_id"), str):
            class_finding_by_item[str(f.payload["item_id"])] = f

    for f in findings:
        parents: list[ParentRef] = [*doc_parents]
        iid = f.payload.get("item_id")
        if f.type == "scenario_result" and isinstance(iid, str):
            if iid in class_finding_by_item:
                cf = class_finding_by_item[iid]
                parents.append(ParentRef(id=cf.finding_id, kind="finding", hash=output_hash(cf)))
            it = item_by_id.get(iid)
            if it and it.lead_time_result_id:
                lt_views = session.lead_times.get(iid, ())
                lt_hash = lt_views[0].result_id if lt_views else it.lead_time_result_id
                parents.append(ParentRef(id=it.lead_time_result_id, kind="result", hash=lt_hash))
        elif isinstance(iid, str) and iid in item_by_id:
            it = item_by_id[iid]
            if it.lead_time_result_id:
                lt_views = session.lead_times.get(iid, ())
                lt_hash = lt_views[0].result_id if lt_views else it.lead_time_result_id
                parents.append(ParentRef(id=it.lead_time_result_id, kind="result", hash=lt_hash))
            if it.compliance_result_id:
                parents.append(
                    ParentRef(
                        id=it.compliance_result_id,
                        kind="result",
                        hash=it.compliance_result_id,
                    )
                )
            parents.append(
                ParentRef(id="config/rulepacks/schedule_risk.yaml", kind="config", hash=rp_hash)
            )
        else:
            parents.append(
                ParentRef(
                    id="config/schedule_risk/dcma_pam_200_1.yaml",
                    kind="config",
                    hash=dcma_hash,
                )
            )

        if parents:
            await st.record_edges(child=Ref(id=f.finding_id, kind="finding"), parents=parents)
