"""Published product discovery entry points for fixed pipeline mode."""

from collections.abc import Mapping
from typing import ClassVar

from amber.core.agent import CoreOutcome, GateEffect, PipelineSpec
from amber.core.contract import Envelope, ErrorItem, Evidence, SpecialistId, StrictModel
from amber.core.contract.registries import ErrorCode
from amber.core.contract.tasks.product_discovery import (
    CandidateProductPayload,
    FindAlternativesTask,
    ResolveProductTask,
)
from amber.core.specialist import BaseSpecialist, RunContext, ToolEntry, register_specialist
from amber.specialists.product_discovery.handoffs import (
    build_pd_ho_1,
    build_pd_ho_2,
    build_pd_ho_3,
    build_pd_ho_4,
)
from amber.specialists.product_discovery.pipeline import FIND_PIPELINE, RESOLVE_PIPELINE


@register_specialist
class ProductDiscoverySpecialist(BaseSpecialist):
    id: ClassVar[SpecialistId] = "product_discovery"
    version: ClassVar[str] = "0.1.0"
    tools: ClassVar[Mapping[str, ToolEntry]] = {
        "product_discovery.find_alternatives": ToolEntry(
            FindAlternativesTask,
            (
                "product_discovery.substitution_clause",
                "product_discovery.candidate_product",
                "product_discovery.matrix_cell",
                "product_discovery.requirement_extracted",
                "product_discovery.injection_quarantined",
            ),
            "medium",
            "Check substitution constraints before seeking alternatives.",
        ),
        "product_discovery.resolve_product": ToolEntry(
            ResolveProductTask,
            (
                "product_discovery.specified_product_identity",
                "product_discovery.injection_quarantined",
            ),
            "small",
            "Identify products from verified maker and model text.",
        ),
    }

    def pipeline(self, tool: str) -> PipelineSpec:
        return FIND_PIPELINE if tool == "product_discovery.find_alternatives" else RESOLVE_PIPELINE

    async def pre_core(self, tool: str, task: StrictModel, ctx: RunContext) -> StrictModel:
        return task

    async def post_core(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> CoreOutcome:
        clauses = [
            finding
            for finding in outcome.findings
            if finding.type == "product_discovery.substitution_clause"
        ]
        if clauses:
            outcome.gates.append(
                GateEffect(
                    "A1-H1",
                    "blocked",
                    tuple(finding.finding_id for finding in clauses),
                    ErrorItem(
                        code=ErrorCode.SUBSTITUTION_NOT_PERMITTED,
                        message="The cited clause restricts substitutions.",
                        retryable=False,
                    ),
                )
            )
        elif any(check.check_id == "A1-H8" for check in outcome.checks_run):
            outcome.gates.append(GateEffect("A1-H8", "needs_human"))
        elif any(
            check.check_id == "PD-S3" and check.result == "fail" for check in outcome.checks_run
        ):
            outcome.status = "partial"
            outcome.errors.append(
                ErrorItem(
                    code=ErrorCode.SOURCE_UNAVAILABLE,
                    message="The search source is unavailable after gateway retries.",
                    retryable=True,
                )
            )
        elif not outcome.findings:
            outcome.gates.append(
                GateEffect(
                    "A1-H9",
                    "abstained",
                    error=ErrorItem(
                        code=ErrorCode.INSUFFICIENT_EVIDENCE,
                        message="No verified product identity or alternative was found.",
                        retryable=False,
                    ),
                )
            )
        elif isinstance(outcome.data, FindAlternativesTask):
            outcome.gates.append(GateEffect("PD-H1", "partial"))
        elif isinstance(outcome.data, ResolveProductTask) and len(outcome.findings) < len(
            outcome.data.mentions
        ):
            outcome.gates.append(GateEffect("A1-H2", "partial"))
        return outcome

    def assemble(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> Envelope:
        task = outcome.data
        if isinstance(task, FindAlternativesTask) and outcome.status != "blocked":
            makers: list[tuple[CandidateProductPayload, Evidence]] = []
            for finding in outcome.findings:
                if finding.type != "product_discovery.candidate_product":
                    continue
                candidate = CandidateProductPayload.model_validate(finding.payload)
                evidence = outcome.evidence[candidate.verify_span_evidence_id]
                if not evidence.verified:
                    continue
                makers.append((candidate, evidence))
                linked_ids = [finding.finding_id]
                linked_ids.extend(
                    cell.finding_id
                    for cell in outcome.findings
                    if cell.type == "product_discovery.matrix_cell"
                    and cell.payload.get("product_id") == candidate.product_id
                )
                for handoff in (
                    build_pd_ho_1(candidate, task, linked_ids),
                    build_pd_ho_2(candidate, task, large=ctx.size == "large"),
                    build_pd_ho_4(candidate, task, large=ctx.size == "large"),
                ):
                    if handoff is not None:
                        outcome.handoff_requests.append(handoff)
            maker_handoff = build_pd_ho_3(makers)
            if maker_handoff is not None:
                outcome.handoff_requests.append(maker_handoff)
        return super().assemble(tool, outcome, ctx)
