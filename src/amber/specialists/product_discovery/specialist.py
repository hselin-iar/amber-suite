"""Published product discovery entry points for fixed pipeline mode."""

from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any, ClassVar

from amber.core.agent import (
    AgentSpec,
    Budget,
    CoreOutcome,
    GateEffect,
    PipelineSpec,
    register_agent_spec,
)
from amber.core.contract import Envelope, ErrorItem, Evidence, Finding, SpecialistId, StrictModel
from amber.core.contract.registries import ErrorCode, RoleAlias
from amber.core.contract.tasks.product_discovery import (
    DOMAIN_EVENTS,
    CandidateByText,
    CandidateProductPayload,
    CompareCandidatesTask,
    FindAlternativesTask,
    ResolveProductTask,
)
from amber.core.specialist import (
    BaseSpecialist,
    CorePlan,
    CoreUnit,
    Phase,
    RunContext,
    ToolEntry,
    register_specialist,
)
from amber.core.store import ParentRef, Ref, Staleness, output_hash
from amber.core.tools import ToolSet
from amber.specialists.product_discovery.handoffs import (
    build_pd_ho_1,
    build_pd_ho_2,
    build_pd_ho_3,
    build_pd_ho_4,
    build_pd_ho_5,
)
from amber.specialists.product_discovery.pipeline import (
    COMPARE_PIPELINE,
    FIND_PIPELINE,
    RESOLVE_PIPELINE,
)
from amber.specialists.product_discovery.prompts import PD_PROMPTS
from amber.specialists.product_discovery.repo import ProductDiscoveryRepo
from amber.specialists.product_discovery.tools import build_toolset


def _resolve_product_scope(
    ctx: RunContext, prod_id: str, origin_finding_ids: Sequence[str] = ()
) -> str | None:
    """Resolve the single document/storage scope for a stored CandidateByProduct."""
    for finding_id in dict.fromkeys(origin_finding_ids):
        try:
            finding = ctx.findings.get(finding_id)
        except KeyError:
            continue
        if (
            finding.type == "product_discovery.candidate_product"
            and finding.payload.get("product_id") == prod_id
        ):
            doc_id = finding.payload.get("source_document_id")
            if isinstance(doc_id, str) and doc_id:
                return ctx.docs.document(doc_id).scope_id
    try:
        repo = ctx.store.repo(ProductDiscoveryRepo)
    except (AttributeError, KeyError, NotImplementedError, TypeError):
        return None
    for sid in sorted(ctx.scope_ids):
        rec = repo.load_candidate_by_product(prod_id, scope_id=sid)
        if rec is None:
            continue
        doc_id = rec.get("source_document_id")
        if isinstance(doc_id, str) and doc_id:
            return ctx.docs.document(doc_id).scope_id
        return sid
    return None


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
    DOMAIN_EVENTS: ClassVar[Mapping[str, type[StrictModel]]] = DOMAIN_EVENTS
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
        "product_discovery.compare_candidates": ToolEntry(
            CompareCandidatesTask,
            (
                "product_discovery.substitution_clause",
                "product_discovery.candidate_product",
                "product_discovery.matrix_cell",
                "product_discovery.requirement_extracted",
                "product_discovery.injection_quarantined",
                "product_discovery.evidence_conflict",
                "product_discovery.claim_only_certification",
                "product_discovery.human_lookup_required",
            ),
            "small",
            "Compare candidate datasheets against requirements within isolated scopes.",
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

    def toolset(self, ctx: RunContext) -> ToolSet:
        if ctx.tool == "product_discovery.resolve_product" and ctx.mode == "pipeline":
            return ToolSet.empty()
        return build_toolset(ctx)

    def pipeline(self, tool: str) -> PipelineSpec:
        if tool == "product_discovery.find_alternatives":
            return FIND_PIPELINE
        if tool == "product_discovery.compare_candidates":
            return COMPARE_PIPELINE
        return RESOLVE_PIPELINE

    def plan_core(self, ctx: RunContext) -> CorePlan:
        private = ctx.profile.kind == "private" or ctx.profile.location_policy == "LOCAL_ONLY"
        if ctx.tool == "product_discovery.compare_candidates":
            task = CompareCandidatesTask.model_validate(ctx.request.task)
            spec_scopes: set[str] = set()
            for doc_id in (
                *task.division01_document_ids,
                *([task.spec_ref.document_id] if task.spec_ref else ()),
                *(
                    [task.substitution_context.clause_document_id]
                    if task.substitution_context and task.substitution_context.clause_document_id
                    else ()
                ),
            ):
                spec_scopes.add(ctx.docs.document(doc_id).scope_id)
            rem = ctx.budget.remaining()
            count = len(task.candidates)
            sub_cap = Budget(
                tools=max(1, rem.tools // count),
                tokens=max(1, rem.tokens // count),
                cost=(rem.cost / count if rem.cost is not None else None),
                wall_ms=max(1, rem.wall_ms),
            )
            units: list[CoreUnit] = []
            for idx, candidate in enumerate(task.candidates):
                cand_scopes = set(spec_scopes)
                if isinstance(candidate, CandidateByText):
                    cand_scopes.add(ctx.docs.document(candidate.datasheet_document_id).scope_id)
                else:
                    prod_scope = _resolve_product_scope(
                        ctx, candidate.product_id, task.origin_finding_ids
                    )
                    if prod_scope is not None:
                        cand_scopes.add(prod_scope)
                units.append(
                    CoreUnit(
                        unit_id=f"cand-{idx}",
                        scope_ids=frozenset(cand_scopes),
                        sub_budget=ctx.budget.child(sub_cap),
                    )
                )
            prompt_ids = ["pd_value_sample"] if ctx.mode == "agentic" else []
            return CorePlan(
                phases=[
                    Phase(
                        name="compare",
                        toolset_phase="compare",
                        prompt_ids=prompt_ids,
                        budget_share=Decimal(1),
                        per_unit=True,
                    )
                ],
                units=units,
            )
        if ctx.tool == "product_discovery.find_alternatives":
            prompt_ids = (
                ["pd_lead_local" if private else "pd_lead"] if ctx.mode == "agentic" else []
            )
            return CorePlan(
                phases=[
                    Phase(
                        name="core",
                        toolset_phase="lead",
                        prompt_ids=prompt_ids,
                        budget_share=Decimal(1),
                    )
                ]
            )
        return super().plan_core(ctx)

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
        if outcome.budget_exhausted:
            return outcome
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
                isinstance(outcome.data, FindAlternativesTask | CompareCandidatesTask)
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
        elif isinstance(outcome.data, FindAlternativesTask | CompareCandidatesTask):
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


for _phase in ("core", "compare"):
    register_agent_spec(
        "product_discovery",
        AgentSpec(
            role=RoleAlias.MID,
            claim_role=RoleAlias.SMALL,
            prompts=PD_PROMPTS,
        ),
        phase=_phase,
    )
