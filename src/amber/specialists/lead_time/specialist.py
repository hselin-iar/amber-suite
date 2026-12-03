"""Lead-time specialist entry points for the shared runner."""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, ClassVar, cast

from amber.core.agent import CoreOutcome, PipelineSpec
from amber.core.contract import Envelope, ErrorCode, ErrorItem, Finding, SpecialistId, StrictModel
from amber.core.contract.tasks.lead_time import (
    CheckQuoteTask,
    EstimateLeadTimeTask,
    RefreshEvidenceTask,
)
from amber.core.specialist import BaseSpecialist, RunContext, ToolEntry, register_specialist
from amber.core.store import EvidenceRowRepo, ParentRef, Ref, Staleness
from amber.specialists.lead_time.adapters.snapshot_rows import persist_verified_rows
from amber.specialists.lead_time.adapters.sources_registry import load_sources_registry
from amber.specialists.lead_time.config import load_config
from amber.specialists.lead_time.handoffs import plan_handoffs
from amber.specialists.lead_time.pipeline import (
    CHECK_QUOTE_PIPELINE,
    ESTIMATE_PIPELINE,
    REFRESH_PIPELINE,
    EstimateState,
    QuoteCheckState,
    RefreshState,
)

_PIPELINES = {
    "lead_time.check_quote": CHECK_QUOTE_PIPELINE,
    "lead_time.estimate_lead_time": ESTIMATE_PIPELINE,
    "lead_time.refresh_evidence": REFRESH_PIPELINE,
}


async def record_lead_time_edges(
    staleness: Staleness,
    ctx: RunContext,
    findings: Sequence[Finding],
    evidence: Mapping[str, object],
) -> None:
    """Record staleness edges for released lead-time findings (DOC3 §P.5)."""
    parents: list[ParentRef] = []
    for doc_id in ctx.request.document_ids:
        try:
            rec = ctx.docs.document(doc_id)
        except KeyError:
            continue
        parents.append(ParentRef(doc_id, "document", rec.document_version_hash))
    if ctx.request.snapshot_id:
        parents.append(ParentRef(ctx.request.snapshot_id, "snapshot", ctx.request.snapshot_id))
    parents.append(ParentRef(f"rulepack:{ctx.rulepack.id}", "config", ctx.rulepack.hash))
    parents.append(
        ParentRef(f"jurisdiction:{ctx.jurisdiction.id}", "config", ctx.jurisdiction.hash)
    )
    raw_items = ctx.request.task.get("items")
    if isinstance(raw_items, list):
        for item in cast("list[Any]", raw_items):
            if not isinstance(item, Mapping):
                continue
            item_map = cast("Mapping[str, Any]", item)
            for ref_key in ("quote_refs", "maker_evidence_refs"):
                raw_refs = item_map.get(ref_key)
                if not isinstance(raw_refs, list):
                    continue
                for ref in cast("list[Any]", raw_refs):
                    if isinstance(ref, Mapping):
                        ref_fid = cast("Mapping[str, Any]", ref).get("finding_id")
                        if isinstance(ref_fid, str):
                            parents.append(ParentRef(ref_fid, "finding", ref_fid))
    for finding in findings:
        item_parents = list(parents)
        for eid in finding.evidence_ids:
            ev = evidence.get(eid)
            doc_id = getattr(ev, "document_id", None)
            doc_hash = getattr(ev, "document_version_hash", None)
            if isinstance(doc_id, str) and isinstance(doc_hash, str) and doc_hash:
                item_parents.append(ParentRef(doc_id, "document", doc_hash))
            ch = getattr(ev, "content_hash", None)
            if isinstance(ch, str) and ch:
                item_parents.append(ParentRef(eid, "evidence", ch))
        await staleness.record_edges(Ref(finding.finding_id, "finding"), item_parents)


@register_specialist
class LeadTimeSpecialist(BaseSpecialist):
    id: ClassVar[SpecialistId] = "lead_time_prediction"
    version: ClassVar[str] = "0.1.0"
    tools: ClassVar[Mapping[str, ToolEntry]] = {
        "lead_time.check_quote": ToolEntry(
            CheckQuoteTask, ("lead_time.quote_check",), "small", "Check a delivery quote."
        ),
        "lead_time.estimate_lead_time": ToolEntry(
            EstimateLeadTimeTask,
            ("lead_time.lead_time_estimate",),
            "medium",
            "Estimate delivery lead time from verified evidence.",
        ),
        "lead_time.refresh_evidence": ToolEntry(
            RefreshEvidenceTask,
            ("lead_time.evidence_row_set",),
            "medium",
            "Verify delivery evidence in the active snapshot.",
        ),
    }

    def pipeline(self, tool: str) -> PipelineSpec:
        return _PIPELINES[tool]

    async def post_core(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> CoreOutcome:
        data = outcome.data
        if isinstance(data, RefreshState) and data.rows and ctx.request.snapshot_id:
            for finding in outcome.findings:
                if finding.type != "lead_time.evidence_row_set" or not finding.evidence_ids:
                    continue
                results = ctx.verifier.verify_finding(finding, outcome.evidence)
                if {result.evidence_id for result in results if result.verified} != set(
                    finding.evidence_ids
                ):
                    continue
                await persist_verified_rows(
                    data.rows.values(), ctx.request.snapshot_id, ctx.store.repo(EvidenceRowRepo)
                )
        if outcome.findings:
            try:
                staleness = ctx.store.repo(Staleness)
            except RuntimeError:
                staleness = None
            if isinstance(staleness, Staleness):
                await record_lead_time_edges(staleness, ctx, outcome.findings, outcome.evidence)
        return outcome

    def assemble(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> Envelope:
        envelope = super().assemble(tool, outcome, ctx)
        if not outcome.handoff_requests:
            planned = plan_handoffs(ctx, outcome, envelope.result_id)
            if planned:
                return envelope.model_copy(update={"handoff_requests": planned})
        return envelope

    async def pre_core(
        self, tool: str, task: StrictModel, ctx: RunContext
    ) -> QuoteCheckState | EstimateState | RefreshState | Envelope:
        root = Path(__file__).resolve().parents[4] / "config"
        config = load_config(root)
        if isinstance(task, CheckQuoteTask):
            return QuoteCheckState(task, config.clock_phrases)
        if isinstance(task, EstimateLeadTimeTask):
            return EstimateState(task, config, load_sources_registry(root / "sources.yaml"))
        if isinstance(task, RefreshEvidenceTask):
            if ctx.request.mode == "ONLINE":
                return self._envelope(
                    ctx,
                    CoreOutcome(
                        mode=ctx.mode,
                        status="blocked",
                        errors=[
                            ErrorItem(
                                code=ErrorCode.EGRESS_DENIED,
                                message="Evidence refresh requires snapshot mode.",
                                retryable=False,
                            )
                        ],
                    ),
                )
            snapshot_id = ctx.request.snapshot_id
            if not snapshot_id or ctx.fetch is None or ctx.fetch.snapshot_id != snapshot_id:
                return self._envelope(
                    ctx,
                    CoreOutcome(
                        mode=ctx.mode,
                        status="abstained",
                        errors=[
                            ErrorItem(
                                code=ErrorCode.OFFLINE_NO_SNAPSHOT,
                                message="The requested snapshot is not active for this run.",
                                retryable=False,
                            )
                        ],
                    ),
                )
            return RefreshState(
                task, load_sources_registry(root / "sources.yaml"), config.clock_phrases
            )
        raise TypeError(f"Unsupported lead-time task for {tool}")
