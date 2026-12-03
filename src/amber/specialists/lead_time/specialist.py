"""Lead-time specialist entry points for the shared runner."""

from collections.abc import Mapping
from pathlib import Path
from typing import Any, ClassVar

from amber.core.agent import CoreOutcome, PipelineSpec
from amber.core.contract import Envelope, ErrorCode, ErrorItem, SpecialistId, StrictModel
from amber.core.contract.tasks.lead_time import (
    CheckQuoteTask,
    EstimateLeadTimeTask,
    RefreshEvidenceTask,
)
from amber.core.specialist import BaseSpecialist, RunContext, ToolEntry, register_specialist
from amber.core.store import EvidenceRowRepo
from amber.core.tools import ToolSet
from amber.specialists.lead_time.adapters.snapshot_rows import persist_verified_rows
from amber.specialists.lead_time.adapters.sources_registry import load_sources_registry
from amber.specialists.lead_time.config import load_config
from amber.specialists.lead_time.pipeline import (
    CHECK_QUOTE_PIPELINE,
    ESTIMATE_PIPELINE,
    REFRESH_PIPELINE,
    EstimateState,
    QuoteCheckState,
    RefreshState,
)
from amber.specialists.lead_time.tools import build_default_toolset

_PIPELINES = {
    "lead_time.check_quote": CHECK_QUOTE_PIPELINE,
    "lead_time.estimate_lead_time": ESTIMATE_PIPELINE,
    "lead_time.refresh_evidence": REFRESH_PIPELINE,
}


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

    def pre_validate(self, raw_task: dict[str, Any], ctx: RunContext) -> Envelope | None:
        if ctx.request.mode == "ONLINE" and (
            ctx.profile.location_policy == "LOCAL_ONLY" or ctx.profile.kind == "private"
        ):
            return self._envelope(
                ctx,
                CoreOutcome(
                    mode=ctx.mode,
                    status="blocked",
                    errors=[
                        ErrorItem(
                            code=ErrorCode.EGRESS_DENIED,
                            message="Private profile prohibits ONLINE mode for lead_time.",
                            retryable=False,
                        )
                    ],
                ),
            )
        return None

    def toolset(self, ctx: RunContext) -> ToolSet:
        return build_default_toolset(ctx)

    def pipeline(self, tool: str) -> PipelineSpec:
        return _PIPELINES[tool]

    async def post_core(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> CoreOutcome:
        data = outcome.data
        if not isinstance(data, RefreshState) or not data.rows or not ctx.request.snapshot_id:
            return outcome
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
        return outcome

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
