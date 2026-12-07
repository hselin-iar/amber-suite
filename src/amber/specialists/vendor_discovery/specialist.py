"""Vendor identity entry point for the deterministic discovery pipeline."""

from collections.abc import Mapping
from decimal import Decimal
from typing import Any, ClassVar

from amber.core.agent import (
    AgentSpec,
    CoreOutcome,
    GateEffect,
    PipelineSpec,
    register_agent_spec,
)
from amber.core.contract import Envelope, ErrorItem, SpecialistId, StrictModel
from amber.core.contract.envelope import OpenItem
from amber.core.contract.ids import digest26
from amber.core.contract.registries import ErrorCode, OpenItemReason, RoleAlias
from amber.core.contract.tasks.vendor_discovery import (
    FindVendorsTask,
    RecheckEntitiesTask,
    ResolveEntityTask,
    VendorCandidatePayload,
)
from amber.core.specialist import (
    BaseSpecialist,
    CorePlan,
    Phase,
    RunContext,
    ToolEntry,
    register_specialist,
)
from amber.core.store import Staleness
from amber.core.tools import ToolSet
from amber.specialists.vendor_discovery.config import load_config
from amber.specialists.vendor_discovery.handoffs import (
    build_prequal_handoff,
    build_review_handoff,
    record_vd_edges,
)
from amber.specialists.vendor_discovery.pipeline import (
    CONFIG_ROOT,
    FIND_PIPELINE,
    RECHECK_PIPELINE,
    RESOLVE_PIPELINE,
    FindState,
    ResolveState,
)
from amber.specialists.vendor_discovery.prompts import VD_PROMPTS
from amber.specialists.vendor_discovery.tools import build_toolset

_VENDOR_FINDING_TYPES = frozenset(
    {
        "vendor_discovery.vendor_candidate",
        "vendor_discovery.vendor_lead_unranked",
    }
)


_NO_SEARCH = (
    "The vendor specialist has no vendor registry connected, so it checked no vendors. Someone "
    "must confirm any vendor named in the answer, or found by its web search, before use."
)


def _no_search_open_item(ctx: RunContext) -> OpenItem:
    return OpenItem(
        open_item_id="OI-" + digest26([ctx.run_id, "vendor_search_unavailable"]),
        reason_code=OpenItemReason.HUMAN_LOOKUP_REQUIRED,
        needed="Confirm each vendor before use: no vendor registry is connected.",
        from_role="procurement_lead",
        question=_NO_SEARCH,
        answer_schema={},
        blocking=False,
        deadline=None,
        finding_ids=[],
        owner_role="procurement_lead",
    )


@register_specialist
class VendorDiscoverySpecialist(BaseSpecialist):
    id: ClassVar[SpecialistId] = "vendor_discovery"
    version: ClassVar[str] = "0.1.0"
    tools: ClassVar[Mapping[str, ToolEntry]] = {
        "vendor_discovery.find_vendors": ToolEntry(
            FindVendorsTask,
            (
                "vendor_discovery.vendor_candidate",
                "vendor_discovery.vendor_lead_unranked",
                "vendor_discovery.entity_resolved",
                "vendor_discovery.match_candidates",
            ),
            "medium",
            "Find source-backed company leads for discovery.",
        ),
        "vendor_discovery.resolve_entity": ToolEntry(
            ResolveEntityTask,
            (
                "vendor_discovery.entity_resolved",
                "vendor_discovery.match_candidates",
                "vendor_discovery.identity_conflict",
            ),
            "small",
            "Resolve stated company records against verified registry evidence.",
        ),
        "vendor_discovery.recheck_entities": ToolEntry(
            RecheckEntitiesTask,
            (
                "vendor_discovery.entity_status_changed",
                "vendor_discovery.inactive_entity",
                "vendor_discovery.entity_redirect",
            ),
            "small",
            "Compare stored company records with verified registry evidence.",
        ),
    }

    def pre_validate(self, raw_task: dict[str, Any], ctx: RunContext) -> Envelope | None:
        if ctx.request.mode == "ONLINE" and (
            ctx.profile.location_policy == "LOCAL_ONLY" or ctx.profile.kind == "private"
        ):
            return self.policy_blocked(
                ctx, "Private LOCAL_ONLY profile prohibits ONLINE vendor discovery."
            )
        return None

    def toolset(self, ctx: RunContext) -> ToolSet:
        if ctx.tool in {"vendor_discovery.recheck_entities", "vendor_discovery.resolve_entity"}:
            return ToolSet.empty()
        return build_toolset(ctx)

    def pipeline(self, tool: str) -> PipelineSpec:
        if tool == "vendor_discovery.find_vendors":
            return FIND_PIPELINE
        if tool == "vendor_discovery.recheck_entities":
            return RECHECK_PIPELINE
        return RESOLVE_PIPELINE

    def plan_core(self, ctx: RunContext) -> CorePlan:
        if ctx.tool != "vendor_discovery.find_vendors":
            return super().plan_core(ctx)
        prompt_ids = (
            [
                "vd_lead_local"
                if ctx.profile.kind == "private" or ctx.profile.location_policy == "LOCAL_ONLY"
                else "vd_lead"
            ]
            if ctx.mode == "agentic"
            else []
        )
        return CorePlan(
            phases=[
                Phase(
                    name="find",
                    toolset_phase="find",
                    prompt_ids=prompt_ids,
                    budget_share=Decimal(1),
                )
            ]
        )

    async def pre_core(
        self, tool: str, task: StrictModel, ctx: RunContext
    ) -> ResolveState | FindState:
        if isinstance(task, FindVendorsTask):
            return FindState(task=task, config=load_config(CONFIG_ROOT))
        if not isinstance(task, ResolveEntityTask | RecheckEntitiesTask):
            raise TypeError("Vendor identity resolution requires ResolveEntityTask")
        return ResolveState(task=task, config=load_config(CONFIG_ROOT))

    async def _record_staleness(self, outcome: CoreOutcome, ctx: RunContext) -> None:
        if not outcome.findings:
            return
        try:
            staleness = ctx.store.repo(Staleness)
        except RuntimeError:
            staleness = None
        if isinstance(staleness, Staleness):
            await record_vd_edges(staleness, ctx, outcome.findings, outcome.evidence)

    async def post_core(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> CoreOutcome:
        online = tool == "vendor_discovery.find_vendors" and ctx.request.mode == "ONLINE"
        if online:
            outcome.open_items.append(_no_search_open_item(ctx))
        if outcome.budget_exhausted:
            return outcome
        if online:
            named = any(item.type in _VENDOR_FINDING_TYPES for item in outcome.findings)
            outcome.gates.append(
                GateEffect("A3-H10", "partial")
                if named
                else GateEffect(
                    "A3-H9",
                    "abstained",
                    error=ErrorItem(
                        code=ErrorCode.INSUFFICIENT_EVIDENCE,
                        message=_NO_SEARCH,
                        retryable=False,
                    ),
                )
            )
            await self._record_staleness(outcome, ctx)
            return outcome
        if tool == "vendor_discovery.find_vendors":
            if any(item.type in _VENDOR_FINDING_TYPES for item in outcome.findings):
                outcome.gates.append(GateEffect("A3-H10", "partial"))
                await self._record_staleness(outcome, ctx)
                return outcome
            if not any(item.blocking for item in outcome.open_items):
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
                            else "A verified vendor or lead is unavailable.",
                            retryable=False,
                        ),
                    )
                )
            await self._record_staleness(outcome, ctx)
            return outcome
        if tool == "vendor_discovery.recheck_entities" and outcome.checks_run:
            if any(check.result != "pass" for check in outcome.checks_run):
                outcome.gates.append(GateEffect("A3-H10", "partial"))
            await self._record_staleness(outcome, ctx)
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
        await self._record_staleness(outcome, ctx)
        return outcome

    def assemble(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> Envelope:
        if (
            tool == "vendor_discovery.find_vendors"
            and outcome.status != "blocked"
            and outcome.findings
        ):
            candidates: list[tuple[str, VendorCandidatePayload]] = []
            resolved_ids: dict[str, str] = {}
            for finding in outcome.findings:
                if finding.type == "vendor_discovery.entity_resolved":
                    cid = finding.payload.get("company_id")
                    if isinstance(cid, str):
                        resolved_ids.setdefault(cid, finding.finding_id)
                elif finding.type == "vendor_discovery.vendor_candidate":
                    candidates.append(
                        (
                            finding.finding_id,
                            VendorCandidatePayload.model_validate(finding.payload),
                        )
                    )
            if candidates:
                outcome.handoff_requests.extend(
                    build_prequal_handoff(candidates, resolved_finding_ids=resolved_ids or None)
                )
            outcome.handoff_requests.extend(build_review_handoff(outcome.findings))
        return super().assemble(tool, outcome, ctx)


register_agent_spec(
    "vendor_discovery",
    AgentSpec(
        role=RoleAlias.MID,
        claim_role=RoleAlias.MID,
        prompts=VD_PROMPTS,
    ),
    phase="find",
)
