"""Vendor identity entry point for the deterministic discovery pipeline."""

from collections.abc import Mapping
from typing import ClassVar

from amber.core.agent import CoreOutcome, GateEffect, PipelineSpec
from amber.core.contract import ErrorItem, SpecialistId, StrictModel
from amber.core.contract.registries import ErrorCode
from amber.core.contract.tasks.vendor_discovery import RecheckEntitiesTask, ResolveEntityTask
from amber.core.specialist import BaseSpecialist, RunContext, ToolEntry, register_specialist
from amber.specialists.vendor_discovery.config import load_config
from amber.specialists.vendor_discovery.pipeline import (
    CONFIG_ROOT,
    RECHECK_PIPELINE,
    RESOLVE_PIPELINE,
    ResolveState,
)


@register_specialist
class VendorDiscoverySpecialist(BaseSpecialist):
    id: ClassVar[SpecialistId] = "vendor_discovery"
    version: ClassVar[str] = "0.1.0"
    tools: ClassVar[Mapping[str, ToolEntry]] = {
        "vendor_discovery.resolve_entity": ToolEntry(
            ResolveEntityTask,
            ("vendor_discovery.entity_resolved",),
            "small",
            "Resolve stated company records against verified registry evidence.",
        ),
        "vendor_discovery.recheck_entities": ToolEntry(
            RecheckEntitiesTask,
            ("vendor_discovery.entity_status_changed",),
            "small",
            "Compare stored company records with verified registry evidence.",
        ),
    }

    def pipeline(self, tool: str) -> PipelineSpec:
        if tool == "vendor_discovery.recheck_entities":
            return RECHECK_PIPELINE
        return RESOLVE_PIPELINE

    async def pre_core(self, tool: str, task: StrictModel, ctx: RunContext) -> ResolveState:
        if not isinstance(task, ResolveEntityTask | RecheckEntitiesTask):
            raise TypeError("Vendor identity resolution requires ResolveEntityTask")
        return ResolveState(task=task, config=load_config(CONFIG_ROOT))

    async def post_core(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> CoreOutcome:
        if tool == "vendor_discovery.recheck_entities" and outcome.checks_run:
            if any(check.result != "pass" for check in outcome.checks_run):
                outcome.gates.append(GateEffect("A3-H10", "partial"))
            return outcome
        if (
            isinstance(outcome.data, ResolveState)
            and isinstance(outcome.data.task, ResolveEntityTask)
            and outcome.findings
            and len(outcome.findings) < len(outcome.data.task.records)
        ):
            outcome.gates.append(GateEffect("A3-H10", "partial"))
        if not outcome.findings and not outcome.open_items:
            missing = not ctx.request.snapshot_id
            outcome.gates.append(
                GateEffect(
                    "A3-H9" if missing else "A3-H10",
                    "abstained",
                    error=ErrorItem(
                        code=ErrorCode.OFFLINE_NO_SNAPSHOT
                        if missing
                        else ErrorCode.INSUFFICIENT_EVIDENCE,
                        message="No offline snapshot is available."
                        if missing
                        else "A verified registry match is unavailable.",
                        retryable=False,
                    ),
                )
            )
        return outcome
