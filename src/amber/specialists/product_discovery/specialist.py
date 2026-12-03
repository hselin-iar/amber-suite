"""Published product discovery entry points for fixed pipeline mode."""

from collections.abc import Mapping, Sequence
from typing import Any, ClassVar

from amber.core.agent import CoreOutcome, GateEffect, PipelineSpec
from amber.core.contract import Envelope, ErrorItem, Evidence, Finding, SpecialistId, StrictModel
from amber.core.contract.registries import ErrorCode
from amber.core.contract.tasks.product_discovery import (
    CandidateProductPayload,
    FindAlternativesTask,
    ResolveProductTask,
)
from amber.core.specialist import BaseSpecialist, RunContext, ToolEntry, register_specialist
from amber.core.store import ParentRef, Ref, Staleness, output_hash
from amber.specialists.product_discovery.handoffs import (
    build_pd_ho_1,
    build_pd_ho_2,
    build_pd_ho_3,
    build_pd_ho_4,
    build_pd_ho_5,
)
from amber.specialists.product_discovery.pipeline import FIND_PIPELINE, RESOLVE_PIPELINE


async def record_product_discovery_edges(
    staleness: Staleness,
    ctx: RunContext,
    findings: Sequence[Finding],
    evidence: Mapping[str, Evidence],
) -> None:
    """Record DOC3 §P.5 staleness edges from actual cited reads and matrix cells."""
    base_parents: list[ParentRef] = [
        ParentRef(f"rulepack:{ctx.rulepack.id}", "config", ctx.rulepack.hash),
        ParentRef(f"jurisdiction:{ctx.jurisdiction.id}", "config", ctx.jurisdiction.hash),
    ]
    if ctx.request.snapshot_id:
        base_parents.append(ParentRef(ctx.request.snapshot_id, "snapshot", ctx.request.snapshot_id))
    cells_by_product: dict[str, list[Finding]] = {}
    for finding in findings:
        if finding.type == "product_discovery.matrix_cell":
            pid = finding.payload.get("product_id")
            if isinstance(pid, str):
                cells_by_product.setdefault(pid, []).append(finding)
    for finding in findings:
        parents = list(base_parents)
        if finding.type == "product_discovery.candidate_completeness":
            pid = finding.payload.get("product_id")
            if isinstance(pid, str):
                for cell in cells_by_product.get(pid, ()):
                    parents.append(ParentRef(cell.finding_id, "finding", output_hash(cell)))
        else:
            for eid in finding.evidence_ids:
                ev = evidence.get(eid)
                if ev is None:
                    continue
                if ev.document_id and ev.document_version_hash:
                    parents.append(ParentRef(ev.document_id, "document", ev.document_version_hash))
                if ev.fetch_receipt_id:
                    parents.append(ParentRef(ev.fetch_receipt_id, "fetch_receipt", ev.content_hash))
        await staleness.record_edges(Ref(finding.finding_id, "finding"), parents)


@register_specialist
class ProductDiscoverySpecialist(BaseSpecialist):
    id: ClassVar[SpecialistId] = "product_discovery"
    version: ClassVar[str] = "0.1.0"
    tools: ClassVar[Mapping[str, ToolEntry]] = {
        "product_discovery.find_alternatives": ToolEntry(
            FindAlternativesTask,
            (
                "product_discovery.substitution_clause",
                "product_discovery.specified_product_identity",
                "product_discovery.candidate_product",
                "product_discovery.matrix_cell",
                "product_discovery.requirement_extracted",
                "product_discovery.injection_quarantined",
                "product_discovery.evidence_conflict",
                "product_discovery.claim_only_certification",
                "product_discovery.human_lookup_required",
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

    def pre_validate(self, raw_task: dict[str, Any], ctx: RunContext) -> Envelope | None:
        if ctx.request.mode != "ONLINE":
            return None
        if ctx.profile.flags.get("eval_mode") is True or ctx.request.caller.startswith("eval"):
            return self.policy_blocked(
                ctx, "Product discovery evaluations require an offline snapshot."
            )
        if ctx.profile.location_policy == "LOCAL_ONLY" or ctx.profile.web_mode != "ONLINE":
            return self.policy_blocked(
                ctx, "The selected profile prohibits online product discovery."
            )
        return None

    async def pre_core(self, tool: str, task: StrictModel, ctx: RunContext) -> StrictModel:
        return task

    async def post_core(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> CoreOutcome:
        clauses = [
            finding
            for finding in outcome.findings
            if finding.type == "product_discovery.substitution_clause"
            and finding.payload.get("rule_id") == "A1-H1"
            and finding.payload.get("outcome") in ("NOT_PERMITTED", "SOLE_SOURCE")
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
        elif not any(item.blocking for item in outcome.open_items) and (
            not outcome.findings
            or (
                isinstance(outcome.data, FindAlternativesTask)
                and not any(
                    item.type == "product_discovery.candidate_product" for item in outcome.findings
                )
            )
        ):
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
        if outcome.findings:
            try:
                staleness = ctx.store.repo(Staleness)
            except RuntimeError:
                staleness = None
            if isinstance(staleness, Staleness):
                await record_product_discovery_edges(
                    staleness, ctx, outcome.findings, outcome.evidence
                )
        return outcome

    def assemble(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> Envelope:
        task = outcome.data
        pending_spec_review = any(
            item.reason_code == "SUBSTITUTION_CLAUSE"
            or (item.blocking and item.reason_code == "REQUIREMENT_AMBIGUOUS")
            for item in outcome.open_items
        )
        if (
            isinstance(task, FindAlternativesTask)
            and outcome.status != "blocked"
            and not pending_spec_review
        ):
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
            if (review_handoff := build_pd_ho_5(outcome.findings)) is not None:
                outcome.handoff_requests.append(review_handoff)
        return super().assemble(tool, outcome, ctx)
