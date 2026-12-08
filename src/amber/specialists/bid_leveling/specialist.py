"""BidLevelingSpecialist subclassing BaseSpecialist (DOC3 §P.3.4, §P.5, §P.6)."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar, cast

from amber.core.agent import CoreOutcome, GateEffect, PipelineSpec
from amber.core.contract import StrictModel
from amber.core.contract.base import SpecialistId
from amber.core.contract.envelope import CheckRun, DependsOn, Envelope, ErrorItem, OpenItem, Review
from amber.core.contract.evidence import Evidence
from amber.core.contract.finding import Finding
from amber.core.contract.registries import DataClass, ErrorCode, OpenItemReason
from amber.core.contract.tasks.bid_leveling import (
    BL_DEFAULT_SEVERITY,
    CODE_TO_FINDING_TYPE,
    DOMAIN_EVENTS,
    ArithVariant,
    BlFindingType,
    BuildScopeBaselineTask,
    DraftClarificationPackTask,
    EscFields,
    LevelBidsTask,
    Ordering,
    ProcurementMode,
)
from amber.core.errors import register as register_error
from amber.core.specialist import (
    BaseSpecialist,
    CorePlan,
    CoreUnit,
    Phase,
    RulePack,
    RunContext,
    ScopeLockError,
    ToolEntry,
    register_specialist,
)
from amber.core.specialist_answers import answer_schema as typed_answer_schema
from amber.core.store import (
    CompanyRepo,
    DecisionRepo,
    ParentRef,
    Ref,
    ScopeGuard,
    Staleness,
    output_hash,
)
from amber.core.tools import ToolSet
from amber.specialists.bid_leveling import handoffs as bl_handoffs
from amber.specialists.bid_leveling import ids as bl_ids
from amber.specialists.bid_leveling.adapters.ppi_snapshot import load_ppi_snapshot
from amber.specialists.bid_leveling.calcs import (
    make_computed_evidence,
    register_bid_leveling_calcs,
)
from amber.specialists.bid_leveling.confidence import confidence_for
from amber.specialists.bid_leveling.config import (
    BlConfig,
    config_hash,
    default_config_root,
    load_bl_config,
)
from amber.specialists.bid_leveling.domain.arithmetic import check_arith, version_diff
from amber.specialists.bid_leveling.domain.bands import estimate_band
from amber.specialists.bid_leveling.domain.escalation import exposure_band, select_series
from amber.specialists.bid_leveling.domain.money import money_in_text, quantize_amount
from amber.specialists.bid_leveling.domain.ranges import compute_leveled_range
from amber.specialists.bid_leveling.domain.screens import (
    ps_line_low,
    ps_wb_abs,
    ps_wb_rel,
)
from amber.specialists.bid_leveling.domain.validity import compute_validity_record
from amber.specialists.bid_leveling.findings import FindingFactory
from amber.specialists.bid_leveling.models import (
    AdjustmentRec,
    ArithResult,
    BidderBundle,
    CommercialRiskRec,
    CoreState,
    LeveledRangeRec,
    PostCoreState,
    PpiSnapshot,
    RuleEffect,
    ScreenOut,
    ValidityRec,
)
from amber.specialists.bid_leveling.open_items import make_open_item
from amber.specialists.bid_leveling.pipeline import PIPELINES
from amber.specialists.bid_leveling.prompts import register_bid_leveling_agent
from amber.specialists.bid_leveling.rules import RULEPACK
from amber.specialists.bid_leveling.session import BidLevelingSession
from amber.specialists.bid_leveling.statements import term_statement
from amber.specialists.bid_leveling.status import decide_envelope_status
from amber.specialists.bid_leveling.tools import build_toolset

__all__ = ["LEVEL_RESULT_TYPES", "BidLevelingSpecialist"]

LEVEL_RESULT_TYPES: tuple[BlFindingType, ...] = tuple(
    t
    for t in BL_DEFAULT_SEVERITY
    if t != "clarification_draft"  # type: ignore[misc]
)

DESC_BASELINE = (
    "Build or update a price-free scope baseline from specs, RFQs, and addenda. "
    "Never reads bid prices; never ranks, awards, rejects, or sends."
)
DESC_LEVEL = (
    "Level bidder proposals with per-bidder scope isolation and price_view enforcement. "
    "Never ranks without separation margin; never awards, rejects, or sends."
)
DESC_PACK = (
    "Draft CG-2/CG-3 linted neutral clarification questions per bidder from template skeletons. "
    "Drafts only; never sends questions or discloses peer amounts."
)


class _SchemaFieldError(ValueError):
    def __init__(self, field: str, message: str) -> None:
        super().__init__(message)
        self.field = field


register_error(_SchemaFieldError, ErrorCode.SCHEMA_INVALID, False)


class _BlRuleAdapter:
    """Thin RulePack adapter wrapping BidLevelingRulePack for BaseSpecialist."""

    def __init__(self, version: str) -> None:
        self._version = version

    @property
    def version(self) -> str:
        return self._version

    def apply(self, outcome: CoreOutcome, ctx: RunContext) -> CoreOutcome:
        del ctx
        return outcome


@register_specialist
class BidLevelingSpecialist(BaseSpecialist):
    """T1 Specialist: Bid Leveling & Commercial Analysis (`bid_leveling`)."""

    id: ClassVar[SpecialistId] = "bid_leveling"
    version = "0.1.0"
    DOMAIN_EVENTS = DOMAIN_EVENTS
    max_parallel_units = 3
    tools = {  # noqa: RUF012
        "bid_leveling.build_scope_baseline": ToolEntry(
            task_model=BuildScopeBaselineTask,
            result_types=("baseline_line", "baseline_conflict", "document_currency"),
            size_default="small",
            description=DESC_BASELINE,
        ),
        "bid_leveling.level_bids": ToolEntry(
            task_model=LevelBidsTask,
            result_types=LEVEL_RESULT_TYPES,
            size_default="medium",
            description=DESC_LEVEL,
        ),
        "bid_leveling.draft_clarification_pack": ToolEntry(
            task_model=DraftClarificationPackTask,
            result_types=("clarification_draft",),
            size_default="small",
            description=DESC_PACK,
        ),
    }

    def __init__(self, *, config_root: Path | None = None) -> None:
        register_bid_leveling_calcs()
        register_bid_leveling_agent()
        self._config_root = config_root or default_config_root()
        self._cfg: BlConfig | None = None
        self._sessions: dict[str, BidLevelingSession] = {}

    @property
    def cfg(self) -> BlConfig:
        if self._cfg is None:
            self._cfg = load_bl_config(self._config_root)
        return self._cfg

    def rules(self) -> RulePack:
        return _BlRuleAdapter(self.cfg.version)

    def pipeline(self, tool: str) -> PipelineSpec:
        return PIPELINES[tool]

    def toolset(self, ctx: RunContext) -> ToolSet:
        from amber.core.agent import current_phase

        session = self._sessions.get(ctx.run_id)
        if session is None:
            return ToolSet.empty()
        if getattr(session.item, "equipment_class", None) == "other" or ctx.profile.flags.get(
            "read_documents"
        ):
            # Out-of-distribution fallback: the fixed code steps alone. An open tool loop spends
            # the unit's tool cap before they run, and an exhausted unit levels nothing.
            return ToolSet.empty()
        phase = current_phase()
        name = phase.toolset_phase if phase is not None else "bidder"
        return build_toolset(session, phase=name, include_shared=(name != "plug"))

    def pre_validate(self, raw_task: dict[str, Any], ctx: RunContext) -> Envelope | None:
        if ctx.profile.kind == "private" and ctx.request.mode == "ONLINE":
            return self.policy_blocked(ctx, "Private profile refuses ONLINE mode")
        return None

    async def pre_core(
        self, tool: str, task: StrictModel, ctx: RunContext
    ) -> BidLevelingSession | Envelope:
        cfg = self.cfg

        # Step 2: Price gate MUST fire before any docs / findings / llm / registries read.
        if (
            tool in ("bid_leveling.level_bids", "bid_leveling.draft_clarification_pack")
            and ctx.access.price_view is not True
        ):
            return self._envelope(
                ctx,
                CoreOutcome(
                    errors=[
                        ErrorItem(
                            code=ErrorCode.SCOPE_VIOLATION,
                            message="access.price_view=True required before reading bid prices",
                            retryable=False,
                        )
                    ],
                    status="blocked",
                    mode=ctx.mode,
                ),
                status="blocked",
                safe_depends=True,
            )

        raw_keys = tuple(sorted(str(k) for k in ctx.request.task))
        j_mode_raw = ctx.jurisdiction.values.get("bid_leveling.procurement_mode", "private")
        pmode: ProcurementMode
        if j_mode_raw == "federal_sealed":
            pmode = "federal_sealed"
        elif j_mode_raw == "federal_negotiated":
            pmode = "federal_negotiated"
        elif j_mode_raw == "mdb":
            pmode = "mdb"
        else:
            pmode = "private"

        # Narrow build_scope_baseline to price_view=False (§P.3.4 #2).
        has_price_view = tool != "bid_leveling.build_scope_baseline"

        pkg_id = getattr(task, "package_id", ctx.request.package_id)
        if pkg_id != ctx.request.package_id:
            raise _SchemaFieldError(
                "/package_id",
                f"task.package_id {pkg_id!r} != request.package_id {ctx.request.package_id!r}",
            )

        session: BidLevelingSession
        if isinstance(task, BuildScopeBaselineTask):
            session = BidLevelingSession(
                run_id=ctx.run_id,
                request_id=ctx.request.request_id,
                tool=tool,
                package_id=task.package_id,
                task=task,
                cfg=cfg,
                procurement_mode=pmode,
                as_of=ctx.clock.today(),
                currency_basis="USD",
                has_price_view=has_price_view,
                package_scope_ids=ctx.scope_ids,
                all_scope_ids=ctx.scope_ids,
                scope_doc_ids=tuple(task.scope_document_ids),
                owner_estimate_document_id=task.owner_estimate_document_id,
                baseline_id=task.existing_baseline_id or f"BL-{task.package_id}",
                needs_build_baseline=True,
                raw_task_keys=raw_keys,
            )
            if task.existing_baseline_id:
                prior = ctx.findings.for_result(task.existing_baseline_id)
                if prior:
                    session.baseline_id = task.existing_baseline_id
        elif isinstance(task, LevelBidsTask):
            if ctx.request.item_ids and task.item.item_id not in ctx.request.item_ids:
                raise _SchemaFieldError(
                    "/item/item_id",
                    f"item {task.item.item_id!r} not in request.item_ids",
                )
            for bid in task.bids:
                if bid.scope_id not in ctx.scope_ids:
                    raise ScopeLockError(
                        f"bid {bid.bidder_id} scope {bid.scope_id!r} outside run scopes"
                    )
            bid_scope_set = {b.scope_id for b in task.bids}
            bid_doc_set = {did for b in task.bids for did in b.document_ids}
            pkg_scopes = ctx.scope_ids - bid_scope_set or ctx.scope_ids
            scope_docs = tuple(
                did
                for did in ctx.request.document_ids
                if did not in bid_doc_set
                and did != task.owner_estimate_document_id
                and did != task.fx_basis_document_id
                # What a vendor offers is never a requirement of the buyer's.
                and ctx.docs.document(did).doc_type not in _OFFER_DOC_TYPES
            )
            snapshot, offline_no_snap = _load_snapshot_if_available(
                task.index_snapshot_id, ctx, default_root=self._config_root.parent
            )
            needs_build = True
            baseline_id = task.baseline_id or f"BL-{task.package_id}"
            if task.baseline_id:
                prior = ctx.findings.for_result(task.baseline_id)
                if prior:
                    needs_build = False
                elif not scope_docs:
                    raise _SchemaFieldError(
                        "/baseline_id",
                        f"unknown baseline_id {task.baseline_id!r} and no scope documents supplied",
                    )
            session = BidLevelingSession(
                run_id=ctx.run_id,
                request_id=ctx.request.request_id,
                tool=tool,
                package_id=task.package_id,
                task=task,
                cfg=cfg,
                procurement_mode=pmode,
                as_of=task.as_of or ctx.clock.today(),
                currency_basis=task.currency_basis,
                has_price_view=True,
                package_scope_ids=frozenset(pkg_scopes),
                all_scope_ids=ctx.scope_ids,
                scope_doc_ids=scope_docs,
                owner_estimate_document_id=task.owner_estimate_document_id,
                owner_estimate_class=task.owner_estimate_class,
                fx_basis_document_id=task.fx_basis_document_id,
                index_snapshot_id=task.index_snapshot_id,
                snapshot=snapshot,
                offline_no_snapshot=offline_no_snap,
                bids_by_id={b.bidder_id: b for b in task.bids},
                item=task.item,
                expected_award_date=task.expected_award_date,
                expected_shipment_month=task.expected_shipment_month,
                need_by_date=task.need_by_date.date if task.need_by_date else None,
                need_by_evidence_id=(task.need_by_date.evidence_id if task.need_by_date else None),
                scenario_labels={s.bidder_id: s.scenario_label for s in task.scenario_labels},
                requested_outputs=tuple(task.requested_outputs),
                raw_task_keys=raw_keys,
                upstream_results=tuple(task.upstream_results),
                baseline_id=baseline_id,
                needs_build_baseline=needs_build,
            )
            session.isolation.package_scope_ids = session.package_scope_ids
            for bid in task.bids:
                session.isolation.register_unit(bid.bidder_id, bidder_scope_id=bid.scope_id)
        elif isinstance(task, DraftClarificationPackTask):
            bids_map: dict[str, Any] = {}
            draft_summaries: dict[str, dict[str, Any]] = {}
            prior = ctx.findings.for_result(task.leveling_result_id)
            for f in prior:
                bid_id = f.payload.get("bidder_id")
                if not isinstance(bid_id, str) or bid_id not in task.bidder_ids:
                    continue
                summ = draft_summaries.setdefault(bid_id, {"issues": []})
                if f.type == "exclusion":
                    summ["issues"].append(
                        {
                            "issue_kind": "exclusion",
                            "finding_id": f.finding_id,
                            "fields": {"clause_summary": str(f.payload.get("taxonomy_code", "X"))},
                        }
                    )
                elif f.type == "condition":
                    summ["issues"].append(
                        {
                            "issue_kind": "condition",
                            "finding_id": f.finding_id,
                            "fields": {"clause_summary": str(f.payload.get("taxonomy_code", "C"))},
                        }
                    )
                elif f.type == "qualification":
                    summ["issues"].append(
                        {
                            "issue_kind": "qualification",
                            "finding_id": f.finding_id,
                            "fields": {"clause_summary": str(f.payload.get("taxonomy_code", "Q"))},
                        }
                    )
                elif f.type == "line_mapping" and f.payload.get("mapping_status") == "silent":
                    summ["issues"].append(
                        {
                            "issue_kind": "line_silent",
                            "finding_id": f.finding_id,
                            "fields": {
                                "line_ref": str(f.payload.get("baseline_line_id", "BLN")),
                                "line_summary": "specified scope",
                            },
                        }
                    )
            from amber.core.contract.tasks.bid_leveling import BidEntry

            first_doc = ctx.request.document_ids[0] if ctx.request.document_ids else "DOC-1"
            first_scope = next(iter(ctx.scope_ids))
            for bid_id in task.bidder_ids:
                bids_map[bid_id] = BidEntry(
                    bidder_id=bid_id,
                    scope_id=first_scope,
                    document_ids=[first_doc],
                    bid_date=ctx.clock.today(),
                    currency="USD",
                )
            session = BidLevelingSession(
                run_id=ctx.run_id,
                request_id=ctx.request.request_id,
                tool=tool,
                package_id=str(ctx.request.package_id or "PKG-UNKNOWN"),
                task=task,
                cfg=cfg,
                procurement_mode=pmode,
                as_of=ctx.clock.today(),
                currency_basis="USD",
                has_price_view=True,
                package_scope_ids=ctx.scope_ids,
                all_scope_ids=ctx.scope_ids,
                bids_by_id=bids_map,
                draft_source_summaries=draft_summaries,
                raw_task_keys=raw_keys,
                needs_build_baseline=False,
            )
        else:
            raise TypeError(f"Unsupported task model {type(task).__name__}")

        self._sessions[ctx.run_id] = session
        return session

    def plan_core(self, ctx: RunContext) -> CorePlan:
        session = self._sessions.get(ctx.run_id)
        if session is None:
            return CorePlan(
                phases=[
                    Phase(
                        name="core",
                        toolset_phase="baseline",
                        prompt_ids=[],
                        budget_share=Decimal(1),
                    )
                ]
            )

        if session.tool == "bid_leveling.build_scope_baseline":
            return CorePlan(
                phases=[
                    Phase(
                        name="baseline",
                        toolset_phase="baseline",
                        prompt_ids=["bl_baseline"],
                        budget_share=Decimal("1.0"),
                    )
                ]
            )

        if session.tool == "bid_leveling.draft_clarification_pack":
            units = [
                CoreUnit(
                    unit_id=bid_id,
                    scope_ids=frozenset({bid.scope_id}) | session.package_scope_ids,
                    sub_budget=ctx.budget.child(
                        share=Decimal("1") / Decimal(max(1, len(session.bids_by_id)))
                    ),
                )
                for bid_id, bid in sorted(session.bids_by_id.items())
            ]
            return CorePlan(
                phases=[
                    Phase(
                        name="draft",
                        toolset_phase="draft",
                        prompt_ids=["bl_question"],
                        budget_share=Decimal("1.0"),
                        per_unit=True,
                    )
                ],
                units=units,
            )

        # level_bids: per-bidder isolated CoreUnits in phase `bidder`, followed by `plug`.
        from amber.specialists.bid_leveling.budgets import make_bidder_sub_budget, split_budget

        alloc = split_budget(
            ctx,
            session.cfg,
            num_bidders=len(session.bids_by_id),
            needs_build=session.needs_build_baseline,
        )
        session.budget_alloc = alloc

        phases: list[Phase] = []
        if session.needs_build_baseline:
            phases.append(
                Phase(
                    name="baseline",
                    toolset_phase="baseline",
                    prompt_ids=["bl_baseline"],
                    budget_share=alloc.baseline_share,
                )
            )
        phases.append(
            Phase(
                name="bidder",
                toolset_phase="bidder",
                prompt_ids=["bl_structure", "bl_lines", "bl_clauses", "bl_terms", "bl_mapping"],
                budget_share=alloc.bidder_share,
                per_unit=True,
            )
        )
        phases.append(
            Phase(
                name="plug",
                toolset_phase="plug",
                prompt_ids=["bl_plug"],
                budget_share=alloc.plug_share,
            )
        )

        units = [
            CoreUnit(
                unit_id=bid_id,
                scope_ids=frozenset({bid.scope_id}) | session.package_scope_ids,
                sub_budget=make_bidder_sub_budget(ctx, alloc),
            )
            for bid_id, bid in sorted(session.bids_by_id.items())
        ]
        return CorePlan(phases=phases, units=units)

    async def post_core(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> CoreOutcome:
        session = self._sessions.get(ctx.run_id)
        if session is None:
            return outcome

        # Merge session-recorded evidence & upgrade any price-tagged evidence data_class -> "price".
        for eid, ev in session.recorded_evidence.items():
            if eid in session.price_evidence_ids and ev.data_class != DataClass.PRICE:
                ev = ev.model_copy(update={"data_class": DataClass.PRICE})
            outcome.evidence[eid] = ev
        for eid in list(outcome.evidence):
            if (
                eid in session.price_evidence_ids
                and outcome.evidence[eid].data_class != DataClass.PRICE
            ):
                outcome.evidence[eid] = outcome.evidence[eid].model_copy(
                    update={"data_class": DataClass.PRICE}
                )

        # Write trace blob under price_view / internal classification (§P.5 #2).
        blob_cls = DataClass.PRICE if session.has_price_view else DataClass.INTERNAL
        ctx.blobs.put(
            f"run={ctx.run_id};tool={tool};bidders={len(session.bids_by_id)}".encode(),
            data_class=blob_cls,
        )

        # Track any unfinished bidders from unit budget exhaustion.
        for u in outcome.units:
            if u.status == "partial" and u.phase == "bidder":
                session.budget_exhausted_bidders.add(u.unit_id)

        # Audit per-bidder isolation (BL-24 / DE-4): blocked & zero findings released if violated.
        if tool == "bid_leveling.level_bids":
            for bid_id, bid in sorted(session.bids_by_id.items()):
                iso_eff = session.isolation.verify_unit(
                    ctx,
                    bid_id,
                    step_id="bidder",
                    bidder_scope_id=bid.scope_id,
                )
                session.rule_effects.append(iso_eff)
                if iso_eff.status_floor == "blocked":
                    outcome.findings = []
                    outcome.errors.append(
                        ErrorItem(
                            code=ErrorCode.SCOPE_VIOLATION,
                            message=f"BL-24 bidder scope isolation violated by {bid_id}",
                            retryable=False,
                        )
                    )
                    outcome.gates.append(
                        GateEffect(rule_id="BL-24", effect="blocked", finding_ids=())
                    )
                    outcome.status = "blocked"
                    return outcome

        factory = FindingFactory(session.package_id)
        findings: list[Finding] = []
        ev_map: dict[str, Evidence] = outcome.evidence

        def _cite_calc(expr_id: str, subject: str, val: Any, *, priced: bool = False) -> list[str]:
            ev = make_computed_evidence(
                expr_id=expr_id,
                computation_id=bl_ids.computation_id(expr_id, "1", {"s": subject, "v": str(val)}),
                subject=subject,
                value=val,
                data_class=DataClass.PRICE if priced else DataClass.INTERNAL,
            )
            ev_map[ev.evidence_id] = ev
            if priced:
                session.price_evidence_ids.add(ev.evidence_id)
            return [ev.evidence_id]

        if tool == "bid_leveling.build_scope_baseline":
            for lid, bline in sorted(session.baseline_lines.items()):
                eids = list(bline.evidence_ids) or _cite_calc("bl.code.v1", lid, lid)
                findings.append(
                    factory.build(
                        "baseline_line",
                        {
                            "baseline_id": bline.baseline_id,
                            "baseline_line_id": lid,
                            "text": bline.text[:500],
                            "spec_ref": bline.spec_ref,
                            "taxonomy_family": bline.taxonomy_family,
                            "quantity": bline.quantity,
                            "unit": bline.unit,
                            "required_by": bline.required_by,
                            "superseded_by": bline.superseded_by,
                            "item_ids": list(bline.item_ids),
                        },
                        evidence_ids=eids,
                        confidence=confidence_for(
                            "baseline_line",
                            gates_pass=True,
                            agreement_ratio=Decimal("1.0"),
                            repaired=False,
                            ocr_low=False,
                        ),
                        severity="info",
                        value_evidence_ids={},
                    )
                )
            for cf in session.baseline_conflicts:
                eids = list(cf.evidence_ids)
                if len(eids) < 2:
                    eids = [*eids, *_cite_calc("bl.code.v1", f"cf:{cf.variant}", cf.variant)]
                findings.append(
                    factory.build(
                        "baseline_conflict",
                        {
                            "baseline_id": cf.baseline_id,
                            "baseline_line_ids": list(cf.baseline_line_ids),
                            "variant": cf.variant,
                            "source_evidence_ids": eids[:2],
                        },
                        evidence_ids=eids,
                        confidence=confidence_for(
                            "baseline_conflict",
                            gates_pass=True,
                            agreement_ratio=Decimal("1.0"),
                            repaired=False,
                            ocr_low=False,
                        ),
                        severity="review",
                        value_evidence_ids={},
                    )
                )
            dc_status = "current" if session.addenda_issued else "revision_unknown"
            dc_eids = _cite_calc("bl.code.v1", f"dc:{session.baseline_id}", dc_status)
            findings.append(
                factory.build(
                    "document_currency",
                    {
                        "baseline_id": session.baseline_id or f"BL-{session.package_id}",
                        "bidder_id": None,
                        "addenda_issued": list(session.addenda_issued),
                        "addenda_acknowledged": list(session.addenda_issued),
                        "status": dc_status,
                    },
                    evidence_ids=dc_eids,
                    confidence=confidence_for(
                        "document_currency",
                        gates_pass=True,
                        agreement_ratio=Decimal("1.0"),
                        repaired=False,
                        ocr_low=False,
                    ),
                    severity="info",
                    value_evidence_ids={},
                )
            )
            outcome.findings = findings
            await _record_bl_staleness(session, findings, ctx)
            outcome.status = "complete"
            return outcome

        if tool == "bid_leveling.draft_clarification_pack":
            for dr in session.drafts:
                eids = _cite_calc("bl.code.v1", dr.draft_id, dr.template_id)
                findings.append(
                    factory.build(
                        "clarification_draft",
                        {
                            "bidder_id": dr.bidder_id,
                            "issue_finding_id": dr.issue_finding_id,
                            "issue_subject_key": dr.issue_finding_id,
                            "template_id": dr.template_id,
                            "template_set_version": dr.template_set_version,
                            "question_text": dr.question_text[:500],
                            "cg2_pass": dr.cg2_pass,
                            "cg3_flag": dr.cg3_flag,
                            "rewrites_used": dr.rewrites_used,
                            "status": dr.status,
                        },
                        evidence_ids=eids,
                        confidence=confidence_for(
                            "clarification_draft",
                            gates_pass=dr.cg2_pass,
                            agreement_ratio=Decimal("1.0"),
                            repaired=dr.rewrites_used > 0,
                            ocr_low=False,
                        ),
                        severity="review" if (not dr.cg2_pass or dr.cg3_flag) else "info",
                        value_evidence_ids={},
                    )
                )
                if not dr.cg2_pass and dr.status == "dropped_after_rewrite":
                    outcome.errors.append(
                        ErrorItem(
                            code=ErrorCode.POLICY_BLOCKED,
                            message=f"CG-2 failed twice for {dr.bidder_id}; draft dropped",
                            retryable=False,
                        )
                    )
            outcome.findings = findings
            outcome.status = (
                "blocked"
                if any(d.status == "dropped_after_rewrite" for d in session.drafts)
                and not any(d.status == "draft" for d in session.drafts)
                else ("complete" if findings else "abstained")
            )
            return outcome

        # --- bid_leveling.level_bids assembly ---
        # Consume CR-02 upstream_results[] and apply entity_resolved / redirects.
        if session.upstream_results:
            upstream_by_res: dict[str, list[Finding]] = {}
            for uref in session.upstream_results:
                if uref.result_id in upstream_by_res:
                    continue
                try:
                    upstream_by_res[uref.result_id] = ctx.findings.for_result(uref.result_id)
                except Exception:
                    upstream_by_res[uref.result_id] = []
            accepted_up, lb_checks = bl_handoffs.consume_upstream_results(session, upstream_by_res)
            session.accepted_upstream = list(accepted_up)
            if lb_checks:
                session.rule_effects.append(
                    RuleEffect(rule_id="BL-LINKBACK", checks=tuple(lb_checks))
                )
            bl_handoffs.apply_entity_resolved(session, accepted_up)

        store_obj = cast("Any", getattr(ctx, "store", None))
        if store_obj is not None:
            try:
                company_repo = store_obj.repo(CompanyRepo)
            except Exception:
                company_repo = None
            if company_repo is not None:
                redir_checks = bl_handoffs.rebind_redirected_companies(session, company_repo)
                if redir_checks:
                    session.rule_effects.append(
                        RuleEffect(rule_id="BL-COMPANY-REDIRECT", checks=tuple(redir_checks))
                    )

        # Build per-bidder bundles -> adjustments, ranges, validity, escalation, screens
        raw_bundles: dict[str, BidderBundle] = {}
        active_lines = [bl for bl in session.baseline_lines.values() if bl.superseded_by is None]
        currencies_seen = {b.currency for b in session.bids_by_id.values()}
        currency_mixed = len(currencies_seen) > 1

        for bidder_id, bid in sorted(session.bids_by_id.items()):
            lines = tuple(session.bid_lines.get(bidder_id, ()))
            base_lines = [
                ln
                for ln in lines
                if ln.kind in ("price_line", "lump_sum", "allowance", "unit_rate")
            ]
            base_sum = sum((ln.amount for ln in base_lines), Decimal("0"))
            totals = session.stated_totals.get(bidder_id, ())
            arith_res: ArithResult | None = None
            arith_var: ArithVariant | None = None
            two_vers: tuple[str, ...] = ()
            if len(totals) > 1 and len({t[1] for t in totals}) > 1:
                arith_res = version_diff(totals[0][1], totals[1][1], totals[0][0], totals[1][0])
                arith_var = "two_versions"
                two_vers = tuple(t[0] for t in totals)
            elif len(totals) == 1 and base_lines:
                # A quote that states only a total has nothing to add up.
                arith_res = check_arith(
                    totals[0][1],
                    [ln.amount for ln in base_lines],
                    tol_pct=session.cfg.arith_tol_pct,
                    tol_abs=session.cfg.arith_tol_abs,
                )
                if not arith_res.ok:
                    arith_var = arith_res.variant

            base_amount: Decimal | None = (
                totals[0][1]
                if len(totals) == 1 and (not base_lines or (arith_res and arith_res.ok))
                else (base_sum if base_lines else None)
            )
            if arith_res is not None and not arith_res.ok:
                base_amount = None

            # Build Adjustments per baseline line & stated adders/deducts
            adjs: list[AdjustmentRec] = []
            for ln in lines:
                if ln.kind in ("adder", "deduct"):
                    signed = ln.amount if ln.kind == "adder" else -abs(ln.amount)
                    adjs.append(
                        AdjustmentRec(
                            adj_id=f"ADJ-{ln.bid_line_id}",
                            bidder_id=bidder_id,
                            baseline_line_id=ln.baseline_line_id or "STATED",
                            bucket="stated",
                            low=signed,
                            high=signed,
                            plug_basis="P1_stated",
                            basis_evidence_ids=ln.evidence_ids,
                        )
                    )
            b_maps = session.mappings.get(bidder_id, {})
            b_props = session.plug_proposals.get(bidder_id, {})
            for lid, mp in sorted(b_maps.items()):
                if mp.status not in ("silent", "excluded", "conditional") or mp.bid_line_ids:
                    continue
                prop = b_props.get(lid)
                if (
                    prop is not None
                    and prop.valid
                    and prop.low is not None
                    and prop.high is not None
                ):
                    pcts = estimate_band(session.owner_estimate_class, session.cfg.plug_bands)
                    adjs.append(
                        AdjustmentRec(
                            adj_id=prop.proposal_id,
                            bidder_id=bidder_id,
                            baseline_line_id=lid,
                            bucket="estimated",
                            low=prop.low,
                            high=prop.high,
                            plug_basis=prop.basis,
                            basis_evidence_ids=prop.evidence_ids,
                            plug_band_low_pct=pcts[0]
                            if prop.basis == "P2_owner_estimate"
                            else None,
                            plug_band_high_pct=pcts[1]
                            if prop.basis == "P2_owner_estimate"
                            else None,
                            decision_ref=prop.ref if prop.basis == "P4_human" else None,
                        )
                    )
                else:
                    adjs.append(
                        AdjustmentRec(
                            adj_id=f"UNP-{bidder_id}-{lid}",
                            bidder_id=bidder_id,
                            baseline_line_id=lid,
                            bucket="unpriced",
                            low=None,
                            high=None,
                            plug_basis=None,
                            basis_evidence_ids=(),
                            adds_scope=True,
                        )
                    )
            session.adjustments[bidder_id] = adjs

            inj_hits = tuple(session.injection_hits.get(bidder_id, ()))
            intakes = tuple(session.doc_intakes.get(bidder_id, ()))
            intake_probs = tuple(session.intake_problems.get(bidder_id, ()))
            bad_intake = (
                any(not d.readable or d.signed is False for d in intakes) or bool(intake_probs)
            ) and not base_lines

            leveled_rng: LeveledRangeRec | None = None
            if (
                base_amount is not None
                and not inj_hits
                and not bad_intake
                and not (arith_res and not arith_res.ok)
            ):
                cmp_id = bl_ids.computation_id(
                    "compute_leveled_range", "1", {"bidder_id": bidder_id, "base": str(base_amount)}
                )
                leveled_rng = compute_leveled_range(
                    bidder_id,
                    base_amount,
                    adjs,
                    computation_id=cmp_id,
                    currency=bid.currency,
                )

            # Validity & Commercial risk (C-ESC, etc.)
            val_rec: ValidityRec | None = None
            comm_risks: list[CommercialRiskRec] = []
            for trm in session.terms.get(bidder_id, ()):
                if trm.taxonomy_code == "C-VAL":
                    val_rec = compute_validity_record(
                        bidder_id=bidder_id,
                        bid_date=bid.bid_date,
                        validity_days=30,
                        basis="calendar",
                        stated_valid_until=None,
                        as_of=session.as_of,
                        expected_award_date=session.expected_award_date,
                        warn_days=session.cfg.validity_warn_days,
                    )
                elif trm.taxonomy_code in (
                    "C-ESC",
                    "C-PAY",
                    "C-LD",
                    "C-LIA",
                    "C-FM",
                    "C-TTL",
                    "C-TERMS",
                    "X-WAR",
                    "X-STO",
                    "X-TAX",
                ):
                    exp_band = None
                    if trm.taxonomy_code == "C-ESC" and isinstance(trm.fields, EscFields):
                        eq_cls = session.item.equipment_class if session.item else "other"
                        choice = select_series(
                            trm.fields,
                            eq_cls,
                            session.cfg,
                            session.snapshot,
                        )
                        p0 = base_amount or Decimal("0")
                        exp_band = exposure_band(
                            p0,
                            trm.fields.fixed_share,
                            choice,
                            6,
                            trm.fields.cap_pct,
                            trm.fields.floor_pct,
                            session.snapshot,
                            session.cfg,
                        )
                    comm_risk_idx = next(
                        (i for i, cr in enumerate(comm_risks) if cr.c_code == trm.taxonomy_code),
                        None,
                    )
                    if comm_risk_idx is not None:
                        prev_cr = comm_risks[comm_risk_idx]
                        if trm.term_id not in prev_cr.term_ids:
                            comm_risks[comm_risk_idx] = dataclasses.replace(
                                prev_cr, term_ids=(*prev_cr.term_ids, trm.term_id)
                            )
                        continue
                    comm_risks.append(
                        CommercialRiskRec(
                            bidder_id=bidder_id,
                            c_code=cast(Any, trm.taxonomy_code),
                            severity="blocking"
                            if trm.taxonomy_code == "C-TERMS"
                            else (
                                "blocking"
                                if session.procurement_mode == "federal_sealed"
                                and trm.taxonomy_code == "C-ESC"
                                else "review"
                            ),
                            severity_basis=f"jurisdiction:{session.procurement_mode}",
                            term_ids=(trm.term_id,),
                            fields=trm.fields,
                            exposure=exp_band,
                            computation_id=bl_ids.computation_id(
                                "comm_risk", "1", {"b": bidder_id, "c": trm.taxonomy_code}
                            ),
                        )
                    )

            raw_bundles[bidder_id] = BidderBundle(
                bidder_id=bidder_id,
                scope_id=bid.scope_id,
                company_id=bid.company_id,
                bid_date=bid.bid_date,
                currency=bid.currency,
                docs=intakes,
                price_form_complete=(not bad_intake),
                intake_problems=intake_probs,
                acknowledged_addenda=tuple(session.acknowledged_addenda.get(bidder_id, ())),
                base_price_amount=base_amount,
                bid_lines=lines,
                clauses=tuple(session.clauses.get(bidder_id, ())),
                terms=tuple(session.terms.get(bidder_id, ())),
                mappings=tuple(b_maps.values()),
                delivery_claim=session.delivery_claims.get(bidder_id),
                adjustments=tuple(adjs),
                leveled_range=leveled_rng,
                commercial_risks=tuple(comm_risks),
                validity=val_rec,
                injection_hits=inj_hits,
                arith_result=arith_res,
                arith_variant=arith_var,
                two_version_refs=two_vers,
                entity_unresolved=(
                    {
                        "bidder_id": bidder_id,
                        "surface_name": session.identities[bidder_id].surface_name,
                        "source_document_id": session.identities[bidder_id].source_document_id,
                    }
                    if bid.company_id is None and bidder_id in session.identities
                    else None
                ),
            )

        # Screens per bidder (BL-6 / BL-25)
        lows_in_order = [
            b.leveled_range.low for b in raw_bundles.values() if b.leveled_range is not None
        ]
        all_bids_sorted = [
            bid_id for bid_id, b in raw_bundles.items() if b.leveled_range is not None
        ]
        updated_with_screens: dict[str, BidderBundle] = {}
        for bidder_id, b in raw_bundles.items():
            scrs: list[ScreenOut] = []
            if b.leveled_range is not None and session.owner_estimate_total:
                scrs.append(
                    ps_wb_abs(
                        b.leveled_range.low,
                        session.owner_estimate_total,
                        session.cfg.ps_wb_abs_pct,
                    )
                )
            if bidder_id in all_bids_sorted:
                scrs.append(
                    ps_wb_rel(
                        lows_in_order,
                        all_bids_sorted.index(bidder_id),
                        session.cfg.ps_wb_rel_sd,
                        min_n=session.cfg.ps_wb_rel_min_n,
                    )
                )
            for ln in b.bid_lines:
                if ln.baseline_line_id:
                    peers = session.peer_amounts_for(ln.baseline_line_id, bidder_id)
                    scrs.append(
                        ps_line_low(
                            ln.amount,
                            peers,
                            session.cfg.ps_line_low_ratio,
                            min_n=session.cfg.ps_min_n,
                            baseline_line_id=ln.baseline_line_id,
                        )
                    )
            updated_with_screens[bidder_id] = dataclasses.replace(b, screens=tuple(scrs))

        core_state = CoreState(
            package_id=session.package_id,
            baseline_id=session.baseline_id,
            baseline_lines=tuple(active_lines),
            bundles=updated_with_screens,
            currency_basis=session.currency_basis,
            as_of=session.as_of,
            expected_award_date=session.expected_award_date,
            addenda_open=bool(session.addenda_unlogged),
            currency_mixed=currency_mixed,
            owner_estimate_by_line=session.owner_estimate_by_line,
            owner_estimate_total=session.owner_estimate_total,
            upstream_stale=session.baseline_stale,
            budget_exhausted_bidders=tuple(sorted(session.budget_exhausted_bidders)),
            has_price_view=session.has_price_view,
        )

        post_state: PostCoreState = RULEPACK.apply(
            core_state,
            session.cfg,
            procurement_mode=session.procurement_mode,
            raw_task_keys=session.raw_task_keys,
        )
        session.bundles = dict(post_state.core.bundles)
        all_effs = [*session.rule_effects, *post_state.effects]

        # Materialize findings via FindingFactory
        for lid, bline in sorted(session.baseline_lines.items()):
            eids = list(bline.evidence_ids) or _cite_calc("bl.code.v1", lid, lid)
            findings.append(
                factory.build(
                    "baseline_line",
                    {
                        "baseline_id": bline.baseline_id,
                        "baseline_line_id": lid,
                        "text": bline.text[:500],
                        "spec_ref": bline.spec_ref,
                        "taxonomy_family": bline.taxonomy_family,
                        "quantity": bline.quantity,
                        "unit": bline.unit,
                        "required_by": bline.required_by,
                        "superseded_by": bline.superseded_by,
                        "item_ids": list(bline.item_ids),
                    },
                    evidence_ids=eids,
                    confidence=confidence_for(
                        "baseline_line",
                        gates_pass=True,
                        agreement_ratio=Decimal("1.0"),
                        repaired=False,
                        ocr_low=False,
                    ),
                    severity="info",
                    value_evidence_ids={},
                )
            )

        for bidder_id, bundle in sorted(post_state.core.bundles.items()):
            in_eids = _cite_calc("bl.code.v1", f"intake:{bidder_id}", bundle.bidder_state)
            findings.append(
                factory.build(
                    "bid_intake",
                    {
                        "bidder_id": bidder_id,
                        "documents": [d.model_dump(mode="json") for d in bundle.docs],
                        "price_form_complete": bundle.price_form_complete,
                        "intake_ok": bundle.price_form_complete is not False
                        and not bundle.holds.held_intake,
                        "problems": list(bundle.intake_problems),
                        "acknowledged_addenda": list(bundle.acknowledged_addenda),
                    },
                    evidence_ids=in_eids,
                    confidence=confidence_for(
                        "bid_intake",
                        gates_pass=not bundle.holds.held_intake,
                        agreement_ratio=Decimal("1.0"),
                        repaired=False,
                        ocr_low=False,
                    ),
                    severity="review" if bundle.holds.held_intake else "info",
                    value_evidence_ids={},
                )
            )
            for mp in bundle.mappings:
                m_eids = _cite_calc(
                    "bl.code.v1", f"map:{bidder_id}:{mp.baseline_line_id}", mp.status
                )
                findings.append(
                    factory.build(
                        "line_mapping",
                        {
                            "baseline_line_id": mp.baseline_line_id,
                            "bidder_id": bidder_id,
                            "mapping_status": mp.status,
                            "bid_line_ids": list(mp.bid_line_ids),
                            "term_ids": list(mp.term_ids),
                            "sweep_log_ref": mp.sweep_log_ref,
                            "included_qty": mp.included_qty,
                            "required_qty": mp.required_qty,
                            "qty_unit": mp.qty_unit,
                            "agreement": str(mp.agreement),
                        },
                        evidence_ids=m_eids,
                        confidence=confidence_for(
                            "line_mapping",
                            gates_pass=True,
                            agreement_ratio=mp.agreement,
                            repaired=False,
                            ocr_low=False,
                        ),
                        severity="review"
                        if mp.status in ("silent", "alternate", "excluded")
                        else "info",
                        value_evidence_ids={"mapping_status": m_eids},
                    )
                )
            for trm in bundle.terms:
                if trm.taxonomy_code in ("C-VAL", "C-DEL"):
                    continue
                ftype = (
                    CODE_TO_FINDING_TYPE.get(trm.taxonomy_code, "condition")
                    if trm.taxonomy_code is not None
                    else "condition"
                )
                entry = session.cfg.taxonomy.get(trm.taxonomy_code) if trm.taxonomy_code else None
                treatment = entry.default_treatment if entry else "review"
                eids = list(trm.evidence_ids) or _cite_calc("bl.code.v1", trm.term_id, trm.polarity)
                clause = next(
                    (
                        c.text
                        for c in session.clauses.get(bidder_id, ())
                        if c.clause_id == trm.clause_ids[0]
                    ),
                    "",
                )
                findings.append(
                    factory.build(
                        ftype,
                        {
                            "bidder_id": bidder_id,
                            "term_id": trm.term_id,
                            "clause_id": trm.clause_ids[0],
                            "taxonomy_code": trm.taxonomy_code,
                            "taxonomy_status": trm.taxonomy_status,
                            "treatment": treatment
                            if treatment in ("adjust", "risk", "block", "route")
                            else "risk",
                            "polarity": trm.polarity,
                            "fields": trm.fields.model_dump(mode="json"),
                            "agreement": str(trm.agreement),
                            "severity_basis": f"jurisdiction:{session.procurement_mode}",
                            "material": bool(bundle.holds.held_deviation),
                        },
                        evidence_ids=eids,
                        confidence=confidence_for(
                            ftype,
                            gates_pass=True,
                            agreement_ratio=trm.agreement,
                            repaired=False,
                            ocr_low=False,
                        ),
                        severity="blocking" if bundle.holds.held_deviation else "review",
                        value_evidence_ids={},
                        statement=term_statement(
                            bidder_id,
                            trm.taxonomy_code,
                            trm.polarity,
                            None if money_in_text(clause) else clause,
                        ),
                    )
                )
            if (
                bundle.arith_result is not None
                and not bundle.arith_result.ok
                and bundle.arith_variant
            ):
                aeids = _cite_calc(
                    "bl.arith.v1", f"arith:{bidder_id}", bundle.arith_variant, priced=True
                )
                findings.append(
                    factory.build(
                        "arithmetic_conflict",
                        {
                            "bidder_id": bidder_id,
                            "variant": bundle.arith_variant,
                            "currency": bundle.currency,
                            "difference_amount": bundle.arith_result.difference,
                            "tolerance_amount": bundle.arith_result.tolerance,
                        },
                        evidence_ids=aeids,
                        confidence=confidence_for(
                            "arithmetic_conflict",
                            gates_pass=False,
                            agreement_ratio=Decimal("1.0"),
                            repaired=False,
                            ocr_low=False,
                        ),
                        severity="blocking",
                        value_evidence_ids={},
                    )
                )
            adj_fids: list[str] = []
            for adj in bundle.adjustments:
                low_q = quantize_amount(adj.low, bundle.currency) if adj.low is not None else None
                high_q = (
                    quantize_amount(adj.high, bundle.currency) if adj.high is not None else None
                )
                adj_eids = _cite_calc(
                    "bl.range.v1",
                    adj.adj_id,
                    str(low_q) if low_q is not None else "unpriced",
                    priced=True,
                )
                adj_f = factory.build(
                    "adjustment",
                    {
                        "bidder_id": bidder_id,
                        "baseline_line_id": adj.baseline_line_id,
                        "bucket": adj.bucket,
                        "low_amount": low_q,
                        "high_amount": high_q,
                        "currency": bundle.currency,
                        "plug_basis": adj.plug_basis,
                        "plug_band_low_pct": adj.plug_band_low_pct,
                        "plug_band_high_pct": adj.plug_band_high_pct,
                        "basis_evidence_ids": list(adj.basis_evidence_ids),
                        "decision_ref": adj.decision_ref,
                        "adds_scope": adj.adds_scope,
                        "computation_id": adj.adj_id,
                    },
                    evidence_ids=adj_eids,
                    confidence=confidence_for(
                        "adjustment",
                        gates_pass=True,
                        agreement_ratio=Decimal("1.0"),
                        repaired=False,
                        ocr_low=False,
                    ),
                    severity="info",
                    value_evidence_ids={"adjustment_low_amount": adj_eids}
                    if low_q is not None
                    else {},
                )
                findings.append(adj_f)
                adj_fids.append(adj_f.finding_id)
            if bundle.leveled_range is not None:
                lr = bundle.leveled_range
                high_q = quantize_amount(lr.high, lr.currency)
                lr_eids = _cite_calc("bl.range.v1", lr.computation_id, str(high_q), priced=True)
                findings.append(
                    factory.build(
                        "leveled_range",
                        {
                            "bidder_id": bidder_id,
                            "currency": lr.currency,
                            "bidder_state": bundle.bidder_state,
                            "holds": list(bundle.hold_reasons),
                            "base_price_amount": quantize_amount(lr.base, lr.currency),
                            "stated_adjustment_amount": quantize_amount(lr.stated_sum, lr.currency),
                            "estimated_adjustment_low_amount": quantize_amount(
                                lr.est_low, lr.currency
                            ),
                            "estimated_adjustment_high_amount": high_q
                            if False
                            else quantize_amount(lr.est_high, lr.currency),
                            "unpriced_line_count": lr.unpriced_count,
                            "leveled_low_amount": quantize_amount(lr.low, lr.currency),
                            "leveled_high_amount": high_q,
                            "range_open": lr.open,
                            "adjustment_finding_ids": adj_fids,
                            "computation_id": lr.computation_id,
                        },
                        evidence_ids=lr_eids,
                        confidence=confidence_for(
                            "leveled_range",
                            gates_pass=True,
                            agreement_ratio=Decimal("1.0"),
                            repaired=False,
                            ocr_low=False,
                        ),
                        severity="review",
                        value_evidence_ids={"leveled_high_amount": lr_eids},
                    )
                )
            for cr in bundle.commercial_risks:
                exp = cr.exposure
                ceids = _cite_calc(
                    "bl.commercial.v1",
                    f"cr:{bidder_id}:{cr.c_code}",
                    str(exp.high if exp and exp.high is not None else cr.c_code),
                    priced=(exp is not None and exp.high is not None),
                )
                findings.append(
                    factory.build(
                        "commercial_risk",
                        {
                            "bidder_id": bidder_id,
                            "c_code": cr.c_code,
                            "exposure_basis": exp.basis if exp else "unquantified",
                            "exposure_low_amount": exp.low if exp else None,
                            "exposure_trend_amount": exp.trend if exp else None,
                            "exposure_high_amount": exp.high if exp else None,
                            "escalation_index_series_id": None,
                            "proxy": exp.proxy if exp else False,
                            "index_values_preliminary": exp.preliminary if exp else False,
                            "index_value_suspect": exp.suspect if exp else False,
                            "severity_basis": cr.severity_basis,
                            "term_ids": list(cr.term_ids),
                            "computation_id": cr.computation_id,
                        },
                        evidence_ids=ceids,
                        confidence=confidence_for(
                            "commercial_risk",
                            gates_pass=True,
                            agreement_ratio=Decimal("1.0"),
                            repaired=False,
                            ocr_low=False,
                        ),
                        severity=cr.severity,
                        value_evidence_ids=(
                            {"exposure_high_amount": ceids}
                            if (exp and exp.high is not None)
                            else {}
                        ),
                    )
                )
            if bundle.delivery_claim is not None:
                dc = bundle.delivery_claim
                deids = list(dc.evidence_ids) or _cite_calc(
                    "bl.code.v1", dc.claim_id, str(dc.weeks_high)
                )
                findings.append(
                    factory.build(
                        "delivery_claim",
                        {
                            "bidder_id": bidder_id,
                            "item_id": dc.item_id,
                            "quantity": dc.quantity,
                            "delivery_weeks_low": dc.weeks_low,
                            "delivery_weeks_high": dc.weeks_high,
                            "delivery_clock_phrase": dc.clock_phrase,
                            "delivery_clock_start": dc.clock_start,
                            "delivery_clock_end": dc.clock_end,
                            "delivery_evidence_id": dc.delivery_evidence_id,
                            "clock_phrase_evidence_id": dc.clock_phrase_evidence_id,
                            "valid_until_date": dc.valid_until.isoformat()
                            if dc.valid_until
                            else None,
                            "quote_date": dc.quote_date.isoformat() if dc.quote_date else None,
                            "delivery_firmness": dc.firmness,
                            "company_id": dc.company_id,
                        },
                        evidence_ids=deids,
                        confidence=confidence_for(
                            "delivery_claim",
                            gates_pass=True,
                            agreement_ratio=Decimal("1.0"),
                            repaired=False,
                            ocr_low=False,
                        ),
                        severity="info",
                        value_evidence_ids={},
                    )
                )
            if bundle.company_id is None and bidder_id in session.identities:
                ident = session.identities[bidder_id]
                ueids = list(ident.evidence_ids) or _cite_calc(
                    "bl.code.v1", f"entity:{bidder_id}", ident.surface_name
                )
                findings.append(
                    factory.build(
                        "entity_unresolved",
                        {
                            "bidder_id": bidder_id,
                            "surface_name": ident.surface_name,
                            "address_text": ident.address_text,
                            "postal_code": ident.postal_code,
                            "country": ident.country,
                            "domain": ident.domain,
                            "phone_business": ident.phone_business,
                            "identifiers": [
                                {
                                    "scheme": i.scheme,
                                    "jurisdiction": i.jurisdiction,
                                    "value": i.value,
                                }
                                for i in ident.identifiers
                            ],
                            "source_document_id": ident.source_document_id,
                            "source_locator": {"page": max(1, ident.source_page), "bbox": None},
                            "resolve_state": "requested",
                        },
                        evidence_ids=ueids,
                        confidence=confidence_for(
                            "entity_unresolved",
                            gates_pass=True,
                            agreement_ratio=Decimal("1.0"),
                            repaired=False,
                            ocr_low=False,
                        ),
                        severity="review",
                        value_evidence_ids={},
                    )
                )
            for scr in bundle.screens:
                if scr.skipped or not scr.fired:
                    continue
                seids = _cite_calc(
                    "bl.screen.v1",
                    f"scr:{bidder_id}:{scr.screen_id}:{scr.baseline_line_id or ''}",
                    str(scr.distance_pct),
                    priced=True,
                )
                findings.append(
                    factory.build(
                        "price_screen",
                        {
                            "bidder_id": bidder_id,
                            "screen_id": scr.screen_id,
                            "benchmark_kind": scr.benchmark_kind,
                            "benchmark_n": scr.benchmark_n,
                            "distance_pct": scr.distance_pct,
                            "threshold": scr.threshold,
                            "baseline_line_id": scr.baseline_line_id,
                            "fired": scr.fired,
                            "computation_id": f"CMP-SCR-{bidder_id}-{scr.screen_id}",
                        },
                        evidence_ids=seids,
                        confidence=confidence_for(
                            "price_screen",
                            gates_pass=True,
                            agreement_ratio=Decimal("1.0"),
                            repaired=False,
                            ocr_low=False,
                        ),
                        severity="review",
                        value_evidence_ids={"distance_pct": seids},
                    )
                )

        # Ordering statement
        if "ordering" in session.requested_outputs:
            final_ordering: Ordering = post_state.ordering
            lm_fid_by_bb: dict[tuple[str, str], str] = {}
            lm_status_by_bb: dict[tuple[str, str], str] = {}
            adj_lids_by_bid: dict[str, set[str]] = {}
            blocking_fids: list[str] = []
            for f in findings:
                if f.severity == "blocking" and f.finding_id not in blocking_fids:
                    blocking_fids.append(f.finding_id)
                bid = f.payload.get("bidder_id")
                lid = f.payload.get("baseline_line_id")
                if not isinstance(bid, str) or not isinstance(lid, str) or not lid:
                    continue
                if f.type == "line_mapping":
                    lm_fid_by_bb[(bid, lid)] = f.finding_id
                    lm_status_by_bb[(bid, lid)] = str(f.payload.get("mapping_status") or "included")
                elif f.type == "adjustment" and f.payload.get("bucket") in (
                    "estimated",
                    "unpriced",
                ):
                    adj_lids_by_bid.setdefault(bid, set()).add(lid)

            driving_pairs: list[tuple[str, str]] = [
                (p.lower, p.higher)
                for p in post_state.pair_verdicts
                if p.relation == "too_close_to_call" and p.lower != p.higher
            ]
            if not post_state.rank_robust:
                ordered_ranges = sorted(
                    (
                        b.leveled_range
                        for b in post_state.core.bundles.values()
                        if b.leveled_range is not None
                    ),
                    key=lambda r: (r.low, r.high, r.bidder_id),
                )
                for idx in range(len(ordered_ranges) - 1):
                    pair_b = (ordered_ranges[idx].bidder_id, ordered_ranges[idx + 1].bidder_id)
                    if pair_b not in driving_pairs and pair_b[0] != pair_b[1]:
                        driving_pairs.append(pair_b)

            driving_fids: list[str] = []
            for left_b, right_b in driving_pairs:
                shared_lids = sorted(
                    {
                        lid
                        for (b, lid) in lm_fid_by_bb
                        if b == left_b and (right_b, lid) in lm_fid_by_bb
                    }
                )
                prioritized = [
                    lid
                    for lid in shared_lids
                    if lm_status_by_bb.get((left_b, lid)) != "included"
                    or lm_status_by_bb.get((right_b, lid)) != "included"
                    or lid in adj_lids_by_bid.get(left_b, ())
                    or lid in adj_lids_by_bid.get(right_b, ())
                ]
                for lid in prioritized or shared_lids:
                    for fid in (lm_fid_by_bb[(left_b, lid)], lm_fid_by_bb[(right_b, lid)]):
                        if fid not in driving_fids:
                            driving_fids.append(fid)

            oeids = _cite_calc(
                "bl.ordering.v1", f"ord:{session.package_id}", final_ordering, priced=True
            )
            findings.append(
                factory.build(
                    "ordering_statement",
                    {
                        "item_id": session.item.item_id if session.item else session.package_id,
                        "ordering": final_ordering,
                        "rank_robust_to_commercial": post_state.rank_robust,
                        "blocking_finding_ids": blocking_fids,
                        "driving_finding_ids": driving_fids,
                        "pairs": [
                            {
                                "lower_bidder_id": p.lower,
                                "higher_bidder_id": p.higher,
                                "relation": p.relation,
                                "separation_margin_amount": str(p.margin_amount)
                                if p.margin_amount is not None
                                else None,
                                "reasons": list(p.reasons),
                            }
                            for p in post_state.pair_verdicts
                        ],
                    },
                    evidence_ids=oeids,
                    confidence=confidence_for(
                        "ordering_statement",
                        gates_pass=(final_ordering == "rank_conditional"),
                        agreement_ratio=Decimal("1.0"),
                        repaired=False,
                        ocr_low=False,
                    ),
                    severity="review",
                    value_evidence_ids={"ordering": oeids},
                )
            )

        # Materialize RuleEffect checks and open items
        names = _reader_names(ctx, session)
        seen_oi: set[str] = {o.open_item_id for o in outcome.open_items}
        for eff in all_effs:
            for chk in eff.checks:
                outcome.checks_run.append(
                    CheckRun(
                        check_id=chk.check_id,
                        result=chk.result,
                        location=chk.location,
                        message=chk.message,
                    )
                )
            for oi_raw in eff.open_items:
                rc = str(oi_raw["reason_code"])
                oid = "OI-" + bl_ids.computation_id("oi", "1", oi_raw)[4:20]
                if oid in seen_oi:
                    continue
                seen_oi.add(oid)
                outcome.open_items.append(
                    OpenItem(
                        open_item_id=oid,
                        reason_code=cast(OpenItemReason, rc),
                        needed=_in_words(str(oi_raw["question"]), names),
                        from_role=self.id,
                        question=_in_words(str(oi_raw["question"]), names),
                        answer_schema=typed_answer_schema(rc),
                        blocking=bool(oi_raw["blocking"]),
                        deadline=None,
                        finding_ids=[str(oi_raw["finding_id"])] if oi_raw.get("finding_id") else [],
                        owner_role=str(oi_raw["owner_role"]),
                    )
                )

        if session.offline_no_snapshot:
            oi_raw = make_open_item(
                reason_code="EXPOSURE_UNQUANTIFIED",
                blocking=False,
                owner_role="estimator",
                question=(
                    "OFFLINE_SNAPSHOT mode active without index snapshot; register PPI snapshot."
                ),
            )
            outcome.open_items.append(
                OpenItem(
                    open_item_id="OI-OFFLINE-SNAP",
                    reason_code=OpenItemReason.EXPOSURE_UNQUANTIFIED,
                    needed=session.package_id,
                    from_role=self.id,
                    question=str(oi_raw["question"]),
                    answer_schema={"snapshot_id": "string"},
                    blocking=False,
                    deadline=None,
                    finding_ids=[],
                    owner_role="estimator",
                )
            )

        handoff_plan = bl_handoffs.plan(
            session,
            findings,
            pair_verdicts=post_state.pair_verdicts,
            evidence_by_id=ev_map,
        )
        for chk in handoff_plan.checks_run:
            outcome.checks_run.append(
                CheckRun(
                    check_id=chk.check_id,
                    result=chk.result,
                    location=chk.location,
                    message=chk.message,
                )
            )
        for oi_raw in handoff_plan.open_items:
            rc = str(oi_raw["reason_code"])
            oid = "OI-" + bl_ids.computation_id("oi", "1", oi_raw)[4:20]
            if oid in seen_oi:
                continue
            seen_oi.add(oid)
            outcome.open_items.append(
                OpenItem(
                    open_item_id=oid,
                    reason_code=cast(OpenItemReason, rc),
                    needed=_in_words(str(oi_raw["question"]), names),
                    from_role=self.id,
                    question=_in_words(str(oi_raw["question"]), names),
                    answer_schema=typed_answer_schema(rc),
                    blocking=bool(oi_raw["blocking"]),
                    deadline=None,
                    finding_ids=[str(oi_raw["finding_id"])] if oi_raw.get("finding_id") else [],
                    owner_role=str(oi_raw["owner_role"]),
                )
            )
        outcome.handoff_requests = handoff_plan.handoffs
        outcome.findings = findings
        await _record_bl_staleness(session, findings, ctx)
        decided = decide_envelope_status(post_state.core, all_effs)
        if decided != "error":
            outcome.status = decided
        return outcome

    def assemble(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> Envelope:
        session = self._sessions.pop(ctx.run_id, None)
        outcome.summary = (
            f"bid_leveling: {len(outcome.findings)} finding(s), "
            f"{len(outcome.open_items)} open item(s); status {outcome.status or 'complete'}."
        )
        env = self._envelope(ctx, outcome, status=outcome.status, safe_depends=True)

        # Append R3 config dependencies & snapshot/baseline provenance
        deps = list(env.depends_on)
        cfg = self.cfg
        for cfg_name in (
            "taxonomy.yaml",
            "synonyms.yaml",
            "index_aliases.yaml",
            "class_defaults.yaml",
            "clarify_templates.yaml",
        ):
            deps.append(
                DependsOn(
                    ref_id=f"config:{cfg_name}",
                    kind="config",
                    version=cfg.version,
                    content_hash=cfg.config_hash,
                )
            )
        if session and session.snapshot is not None:
            deps.append(
                DependsOn(
                    ref_id=f"snapshot:{session.snapshot.snapshot_id}",
                    kind="snapshot",
                    version="1",
                    content_hash=session.snapshot.content_hash,
                )
            )
        if session and session.baseline_id and not session.needs_build_baseline:
            deps.append(
                DependsOn(
                    ref_id=f"baseline:{session.baseline_id}",
                    kind="result",
                    version="1",
                    content_hash=session.cfg.config_hash,
                )
            )
        if session:
            for did, dhash in sorted(session.decisions_read.items()):
                deps.append(
                    DependsOn(
                        ref_id=did,
                        kind="decision",
                        version=None,
                        content_hash=dhash,
                    )
                )

        needs_rev = (
            env.status == "needs_human"
            or tool == "bid_leveling.draft_clarification_pack"
            or any(
                f.severity in ("review", "blocking") or f.confidence.kind == "judgment"
                for f in env.findings
            )
        )
        reason_codes = sorted({c.check_id for c in env.checks_run if c.result == "fail"})
        review = Review(
            status="REQUIRED" if needs_rev else "NOT_REQUIRED",
            reviewer_role="estimator" if needs_rev else None,
            reason_codes=reason_codes,
        )

        valid_untils = [
            b.validity.valid_until
            for b in (session.bundles.values() if session else ())
            if b.validity and b.validity.valid_until is not None
        ]
        return env.model_copy(
            update={
                "depends_on": deps,
                "review": review,
                "valid_until": min(valid_untils) if valid_untils else env.valid_until,
                "as_of": (session.as_of if session else env.as_of),
            }
        )


_OFFER_DOC_TYPES = frozenset(
    {"quote", "bid", "submittal", "vendor_sheet", "datasheet", "nameplate", "certificate", "claim"}
)
_LINE_RUN = re.compile(r"bln-[0-9A-Za-z]+(?:, bln-[0-9A-Za-z]+)*")
_LINES_NAMED = 5


def _reader_names(ctx: RunContext, session: Any) -> dict[str, str]:
    """What a person calls each bid and baseline line: the document's file name, the line's text."""
    names: dict[str, str] = {}
    for bidder_id, bid in session.bids_by_id.items():
        record = ctx.docs.document(bid.document_ids[0])
        names[bidder_id] = f"the quote {record.version or record.document_id}"
    for line_id, line in session.baseline_lines.items():
        text = " ".join(line.text.split())
        names[line_id] = f"“{text if len(text) <= 90 else text[:89].rstrip() + '…'}”"
    return names


def _in_words(question: str, names: Mapping[str, str]) -> str:
    """The question with internal ids replaced by what the documents call them."""

    def lines(match: re.Match[str]) -> str:
        ids = match.group().split(", ")
        named = "; ".join(names.get(i, i) for i in ids[:_LINES_NAMED])
        more = len(ids) - _LINES_NAMED
        return f"{named}; and {more} more" if more > 0 else named

    question = _LINE_RUN.sub(lines, question)
    for key, name in names.items():
        if not key.startswith("bln-"):
            question = re.sub(rf"{re.escape(key)}(?![\w-])", lambda _m, n=name: n, question)
    return question


def _load_snapshot_if_available(
    snapshot_id: str | None,
    ctx: RunContext,
    *,
    default_root: Path,
) -> tuple[PpiSnapshot | None, bool]:
    del ctx
    default_path = default_root / "data" / "snapshots" / "ppi" / "syn_ppi_2026_11.json"
    if default_path.exists():
        snap = load_ppi_snapshot(default_path)
        if snapshot_id is None or snap.snapshot_id == snapshot_id:
            return snap, False
    if snapshot_id is not None:
        return None, True
    return None, False


def _bl_decision_hash(dec: Any) -> str:
    payload = dec.model_dump(mode="json") if hasattr(dec, "model_dump") else dec
    encoded = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


async def _record_bl_staleness(
    session: BidLevelingSession,
    findings: list[Finding],
    ctx: RunContext,
) -> None:
    """Record BL staleness edges from read docs, upstream findings, decisions, and config."""
    store_obj = cast("Any", getattr(ctx, "store", None))
    if store_obj is None:
        return
    try:
        st = store_obj.repo(Staleness)
    except Exception:
        return

    cfg_root = default_config_root()

    def _safe_cfg_hash(rel_parts: tuple[str, ...], fallback: str) -> str:
        p = cfg_root.joinpath(*rel_parts)
        return config_hash(p) if p.exists() else fallback

    tax_hash = _safe_cfg_hash(("bid_leveling", "taxonomy.yaml"), session.cfg.config_hash)
    syn_hash = _safe_cfg_hash(("bid_leveling", "synonyms.yaml"), session.cfg.config_hash)
    alias_hash = _safe_cfg_hash(("bid_leveling", "index_aliases.yaml"), session.cfg.config_hash)
    cls_hash = _safe_cfg_hash(("bid_leveling", "class_defaults.yaml"), session.cfg.config_hash)
    atomizer_hash = hashlib.sha256(f"atomizer:{bl_ids.ATOMIZER_VERSION}".encode()).hexdigest()

    doc_hashes: dict[str, str] = {}
    all_doc_ids = list(session.scope_doc_ids)
    if session.owner_estimate_document_id:
        all_doc_ids.append(session.owner_estimate_document_id)
    for bid in session.bids_by_id.values():
        all_doc_ids.extend(bid.document_ids)
    for ev in session.recorded_evidence.values():
        if ev.document_id:
            all_doc_ids.append(ev.document_id)
    for doc_id in dict.fromkeys(all_doc_ids):
        try:
            doc_rec = ctx.docs.document(doc_id)
            doc_hashes[doc_id] = str(
                getattr(doc_rec, "document_version_hash", None)
                or getattr(doc_rec, "version_hash", "unknown")
            )
        except Exception:
            doc_hashes[doc_id] = "unknown"

    dec_repo: Any = None
    guard = ScopeGuard.for_run(ctx.scope_ids, ctx.access)
    try:
        dec_repo = store_obj.repo(DecisionRepo)
    except Exception:
        dec_repo = None

    dec_hashes_by_id: dict[str, str] = {}
    dec_ids_by_subject: dict[str, list[str]] = {}
    query_subjects = [
        session.package_id,
        session.baseline_id or "",
        *session.bids_by_id.keys(),
        *(f"proxy:{b}" for b in session.bids_by_id),
    ]
    for f in findings:
        dref = f.payload.get("decision_ref")
        if isinstance(dref, str) and dref:
            query_subjects.append(dref)
            dec_hashes_by_id.setdefault(dref, hashlib.sha256(dref.encode("utf-8")).hexdigest())
    if dec_repo is not None:
        for subj in dict.fromkeys(s for s in query_subjects if s):
            try:
                for dec in dec_repo.for_subject(guard, subj):
                    dh = _bl_decision_hash(dec)
                    dec_hashes_by_id[dec.decision_id] = dh
                    session.decisions_read[dec.decision_id] = dh
                    dec_ids_by_subject.setdefault(subj, []).append(dec.decision_id)
            except Exception:
                continue

    baseline_by_lid: dict[str, Finding] = {}
    range_by_bid: dict[str, Finding] = {}
    mappings_by_bb: dict[tuple[str, str], Finding] = {}
    ordering_parents: list[Finding] = []
    for f in findings:
        if f.type == "baseline_line":
            lid = f.payload.get("baseline_line_id")
            if isinstance(lid, str):
                baseline_by_lid[lid] = f
        elif f.type == "leveled_range":
            bid = f.payload.get("bidder_id")
            if isinstance(bid, str):
                range_by_bid[bid] = f
            ordering_parents.append(f)
        elif f.type == "commercial_risk":
            ordering_parents.append(f)
        elif f.type == "line_mapping":
            bid = f.payload.get("bidder_id")
            lid = f.payload.get("baseline_line_id")
            if isinstance(bid, str) and isinstance(lid, str):
                mappings_by_bb[(bid, lid)] = f
        elif f.type in (
            "arithmetic_conflict",
            "possible_material_deviation",
            "injection_text",
        ) or (f.type == "bid_intake" and not bool(f.payload.get("intake_ok", True))):
            ordering_parents.append(f)

    accepted_up = list(session.accepted_upstream)

    for f in findings:
        parents: list[ParentRef] = []
        if f.type in ("baseline_line", "baseline_conflict", "document_currency"):
            parents.extend(
                ParentRef(id=d, kind="document", hash=doc_hashes.get(d, "unknown"))
                for d in session.scope_doc_ids
            )
        elif f.type == "ordering_statement":
            parents.extend(
                ParentRef(id=p.finding_id, kind="finding", hash=output_hash(p))
                for p in ordering_parents
            )
            parents.append(
                ParentRef(id="config:jurisdiction", kind="config", hash=ctx.jurisdiction.hash)
            )
            parents.append(ParentRef(id="config:rulepack", kind="config", hash=ctx.rulepack.hash))
        elif f.type == "price_screen":
            bid = f.payload.get("bidder_id")
            if isinstance(bid, str) and bid in range_by_bid:
                rng_f = range_by_bid[bid]
                parents.append(
                    ParentRef(id=rng_f.finding_id, kind="finding", hash=output_hash(rng_f))
                )
            lid = f.payload.get("baseline_line_id")
            for peer_bid, peer_entry in sorted(session.bids_by_id.items()):
                if peer_bid == bid:
                    continue
                for d in peer_entry.document_ids:
                    parents.append(
                        ParentRef(id=d, kind="document", hash=doc_hashes.get(d, "unknown"))
                    )
                if isinstance(lid, str) and (peer_bid, lid) in mappings_by_bb:
                    pm = mappings_by_bb[(peer_bid, lid)]
                    parents.append(
                        ParentRef(id=pm.finding_id, kind="finding", hash=output_hash(pm))
                    )
                elif peer_bid in range_by_bid:
                    pr = range_by_bid[peer_bid]
                    parents.append(
                        ParentRef(id=pr.finding_id, kind="finding", hash=output_hash(pr))
                    )
        else:
            bid = f.payload.get("bidder_id")
            if isinstance(bid, str) and bid in session.bids_by_id:
                for d in session.bids_by_id[bid].document_ids:
                    parents.append(
                        ParentRef(id=d, kind="document", hash=doc_hashes.get(d, "unknown"))
                    )
            lid = f.payload.get("baseline_line_id")
            if isinstance(lid, str) and lid in baseline_by_lid:
                bf = baseline_by_lid[lid]
                parents.append(ParentRef(id=bf.finding_id, kind="finding", hash=output_hash(bf)))
            parents.extend(
                [
                    ParentRef(id="config:atomizer", kind="config", hash=atomizer_hash),
                    ParentRef(id="config:synonyms.yaml", kind="config", hash=syn_hash),
                    ParentRef(id="config:taxonomy.yaml", kind="config", hash=tax_hash),
                ]
            )
            if f.type == "adjustment":
                basis = f.payload.get("plug_basis")
                if basis == "P2_owner_estimate":
                    est_docs: set[str] = set()
                    if session.owner_estimate_document_id:
                        est_docs.add(session.owner_estimate_document_id)
                    if isinstance(lid, str) and lid in session.owner_estimate_evidence_by_line:
                        oe_ev = session.recorded_evidence.get(
                            session.owner_estimate_evidence_by_line[lid]
                        )
                        if oe_ev is not None and oe_ev.document_id:
                            est_docs.add(oe_ev.document_id)
                    for ev_id in cast("Sequence[Any]", f.payload.get("basis_evidence_ids") or ()):
                        ev_rec = session.recorded_evidence.get(str(ev_id))
                        if ev_rec is not None and ev_rec.document_id:
                            est_docs.add(ev_rec.document_id)
                    for edoc in sorted(est_docs):
                        parents.append(
                            ParentRef(
                                id=edoc,
                                kind="document",
                                hash=doc_hashes.get(edoc, "unknown"),
                            )
                        )
                elif basis == "P4_human":
                    dref = f.payload.get("decision_ref")
                    if isinstance(dref, str) and dref:
                        parents.append(
                            ParentRef(
                                id=dref,
                                kind="decision",
                                hash=dec_hashes_by_id.get(
                                    dref, hashlib.sha256(dref.encode("utf-8")).hexdigest()
                                ),
                            )
                        )
            elif f.type == "commercial_risk":
                parents.extend(
                    [
                        ParentRef(id="config:index_aliases.yaml", kind="config", hash=alias_hash),
                        ParentRef(id="config:class_defaults.yaml", kind="config", hash=cls_hash),
                    ]
                )
                if session.snapshot is not None:
                    parents.append(
                        ParentRef(
                            id=f"snapshot:{session.snapshot.snapshot_id}",
                            kind="snapshot",
                            hash=session.snapshot.content_hash,
                        )
                    )
                if isinstance(bid, str):
                    for did in sorted(
                        set(dec_ids_by_subject.get(f"proxy:{bid}", ()))
                        | set(dec_ids_by_subject.get(bid, ()))
                    ):
                        parents.append(
                            ParentRef(id=did, kind="decision", hash=dec_hashes_by_id[did])
                        )
            elif f.type == "line_mapping" and isinstance(bid, str):
                bundle = session.bundles.get(bid)
                if f.payload.get("mapping_status") == "alternate" or (
                    bundle is not None and bundle.holds.held_compliance
                ):
                    for uf in accepted_up:
                        ubid = uf.payload.get("bidder_id") or uf.payload.get("record_ref")
                        if uf.type.startswith("verdict_") and (ubid is None or ubid == bid):
                            parents.append(
                                ParentRef(
                                    id=uf.finding_id,
                                    kind="finding",
                                    hash=output_hash(uf),
                                )
                            )
            elif f.type == "delivery_claim" and isinstance(bid, str):
                del_ev_id = str(f.payload.get("delivery_evidence_id") or "")
                for uf in accepted_up:
                    ubid = uf.payload.get("bidder_id") or uf.payload.get("record_ref")
                    udev = str(uf.payload.get("delivery_evidence_id") or "")
                    if uf.type in ("quote_check", "scenario_result") and (
                        ubid == bid or (del_ev_id and udev == del_ev_id)
                    ):
                        parents.append(
                            ParentRef(
                                id=uf.finding_id,
                                kind="finding",
                                hash=output_hash(uf),
                            )
                        )

        if parents:
            # Deduplicate while preserving deterministic order.
            seen_p: set[tuple[str, str, str]] = set()
            unique_parents: list[ParentRef] = []
            for p in parents:
                k = (p.id, p.kind, p.hash)
                if k not in seen_p:
                    seen_p.add(k)
                    unique_parents.append(p)
            await st.record_edges(Ref(id=f.finding_id, kind="finding"), unique_parents)
