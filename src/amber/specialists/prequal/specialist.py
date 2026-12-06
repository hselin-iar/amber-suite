"""Pre-qualification entry points for the fixed pipeline runner."""

from collections.abc import Mapping, Sequence
from decimal import Decimal
from pathlib import Path
from typing import ClassVar, cast

from amber.core.agent import (
    AgentSpec,
    Budget,
    CoreOutcome,
    GateEffect,
    PipelineSpec,
    register_agent_spec,
)
from amber.core.contract import (
    Envelope,
    Evidence,
    Finding,
    Region,
    RoleAlias,
    SpecialistId,
    StrictModel,
)
from amber.core.contract.tasks.prequal import (
    AssessVendorsTask,
    BuildCriteriaSetTask,
    CheckExpiryTask,
    Sha256,
    VendorScreenSummaryPayload,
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
from amber.specialists.prequal.config import load_config, validate_overrides
from amber.specialists.prequal.handoffs import build_discovery_followup, build_review_handoff
from amber.specialists.prequal.pipeline import (
    ASSESS_VENDORS_PIPELINE,
    BUILD_CRITERIA_PIPELINE,
    CHECK_EXPIRY_PIPELINE,
    AssessmentState,
    BuildCriteriaState,
    assessment_repo,
    assessment_state,
)
from amber.specialists.prequal.prompts import PQ_PROMPTS
from amber.specialists.prequal.repo import PolicyBlocked
from amber.specialists.prequal.tools import build_toolset

_CONFIG_ROOT = Path(__file__).resolve().parents[4] / "config"


def rekey_vendor_company_id(company_id: str, redirects: Mapping[str, str]) -> str:
    """Resolve redirected pre-qualification vendor IDs deterministically without cycles."""
    current = company_id
    visited: set[str] = set()
    while current in redirects and current not in visited:
        visited.add(current)
        current = redirects[current]
    return current


async def record_prequal_edges(
    staleness: Staleness,
    ctx: RunContext,
    findings: Sequence[Finding],
    evidence: Mapping[str, Evidence],
    *,
    criteria_set_id: str | None = None,
    criteria_set_hash: str | None = None,
) -> None:
    """Record DOC3 §P.5 staleness edges; summaries link via output_hash for early cutoff."""
    base_parents: list[ParentRef] = [
        ParentRef(f"rulepack:{ctx.rulepack.id}", "config", ctx.rulepack.hash),
        ParentRef(f"jurisdiction:{ctx.jurisdiction.id}", "config", ctx.jurisdiction.hash),
    ]
    if ctx.request.snapshot_id:
        base_parents.append(ParentRef(ctx.request.snapshot_id, "snapshot", ctx.request.snapshot_id))
    if criteria_set_id and criteria_set_hash:
        base_parents.append(ParentRef(criteria_set_id, "result", criteria_set_hash))

    criteria_by_company: dict[str, list[Finding]] = {}
    for finding in findings:
        if finding.type == "criterion_result":
            cid = finding.payload.get("company_id")
            if isinstance(cid, str):
                criteria_by_company.setdefault(cid, []).append(finding)

    for finding in findings:
        parents = list(base_parents)
        if finding.type == "vendor_screen_summary":
            cid = finding.payload.get("company_id")
            if isinstance(cid, str):
                for crit in criteria_by_company.get(cid, ()):
                    parents.append(ParentRef(crit.finding_id, "finding", output_hash(crit)))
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
class PrequalSpecialist(BaseSpecialist):
    id: ClassVar[SpecialistId] = "vendor_prequalification"
    version: ClassVar[str] = "0.1.0"
    tools: ClassVar[Mapping[str, ToolEntry]] = {
        "prequal.build_criteria_set": ToolEntry(
            BuildCriteriaSetTask,
            ("criteria_set_built", "policy_line_unmapped", "criterion_restricted"),
            "small",
            "Build and freeze package pre-qualification criteria. Returns evidence states only.",
        ),
        "prequal.assess_vendors": ToolEntry(
            AssessVendorsTask,
            (
                "criterion_result",
                "vendor_screen_summary",
                "expiry_before_milestone",
                "possible_alteration",
                "registry_exclusion_hit",
                "registry_possible_match",
                "coverage_term_issue",
            ),
            "small",
            "Evaluate vendor evidence against a frozen criteria set.",
        ),
        "prequal.check_expiry": ToolEntry(
            CheckExpiryTask,
            ("criterion_result", "vendor_screen_summary", "expiry_before_milestone"),
            "small",
            "Recheck stored vendor criterion expiry dates.",
        ),
    }

    def toolset(self, ctx: RunContext) -> ToolSet:
        if ctx.tool == "prequal.check_expiry":
            return ToolSet.empty()
        return build_toolset(ctx)

    def pipeline(self, tool: str) -> PipelineSpec:
        if tool == "prequal.build_criteria_set":
            return BUILD_CRITERIA_PIPELINE
        if tool == "prequal.assess_vendors":
            return ASSESS_VENDORS_PIPELINE
        return CHECK_EXPIRY_PIPELINE

    def plan_core(self, ctx: RunContext) -> CorePlan:
        private = ctx.profile.kind == "private" or ctx.profile.location_policy == "LOCAL_ONLY"
        if ctx.tool == "prequal.build_criteria_set":
            prompts = (
                (["pq_criteria_local", "pq_format"] if private else ["pq_criteria"])
                if ctx.mode == "agentic"
                else []
            )
            return CorePlan(
                phases=[
                    Phase(
                        name="build_criteria_set",
                        toolset_phase="build_criteria_set",
                        prompt_ids=prompts,
                        budget_share=Decimal(1),
                    )
                ]
            )
        if ctx.tool != "prequal.assess_vendors":
            return super().plan_core(ctx)
        task = AssessVendorsTask.model_validate(ctx.request.task)
        prompts = (
            (
                ["pq_core_local", "pq_coverage_local", "pq_format"]
                if private
                else ["pq_core", "pq_classify", "pq_coverage", "pq_judgment"]
            )
            if ctx.mode == "agentic"
            else []
        )
        pkg_scope = ctx.store.write_scope
        vendor_scopes: dict[str, frozenset[str]] = {}
        for vendor in task.vendors:
            scopes = {pkg_scope}
            for doc_id in vendor.document_ids:
                if doc_id in ctx.request.document_ids:
                    scopes.add(ctx.docs.document(doc_id).scope_id)
            vendor_scopes[vendor.company_id] = frozenset(scopes)
        if len(task.vendors) > 1 and len(set(vendor_scopes.values())) == len(task.vendors):
            rem = ctx.budget.remaining()
            count = len(task.vendors)
            sub_cap = Budget(
                tools=max(1, rem.tools // count),
                tokens=max(1, rem.tokens // count),
                cost=(rem.cost / count if rem.cost is not None else None),
                wall_ms=max(1, rem.wall_ms),
            )
            units = [
                CoreUnit(
                    unit_id=vendor.company_id,
                    scope_ids=vendor_scopes[vendor.company_id],
                    sub_budget=ctx.budget.child(sub_cap),
                )
                for vendor in task.vendors
            ]
            return CorePlan(
                phases=[
                    Phase(
                        name="assess_vendors",
                        toolset_phase="assess_vendors",
                        prompt_ids=prompts,
                        budget_share=Decimal(1),
                        per_unit=True,
                    )
                ],
                units=units,
            )
        return CorePlan(
            phases=[
                Phase(
                    name="assess_vendors",
                    toolset_phase="assess_vendors",
                    prompt_ids=prompts,
                    budget_share=Decimal(1),
                )
            ]
        )

    async def pre_core(
        self, tool: str, task: StrictModel, ctx: RunContext
    ) -> CheckExpiryTask | BuildCriteriaState | AssessmentState | Envelope:
        if isinstance(task, CheckExpiryTask):
            return task
        if isinstance(task, BuildCriteriaSetTask):
            config = load_config(_CONFIG_ROOT, task.policy_profile_id)
            validate_overrides(config.profile, task.override_thresholds)
            doc_hashes: dict[str, Sha256] = {}
            for doc_id in task.policy_document_ids:
                if doc_id in ctx.request.document_ids:
                    raw_hash = ctx.docs.document(doc_id).document_version_hash
                    doc_hashes[doc_id] = (
                        raw_hash if raw_hash.startswith("sha256:") else f"sha256:{raw_hash}"
                    )
            package_id = ctx.request.package_id or "PKG-DEFAULT"
            raw_restricted = ctx.jurisdiction.values.get("prequal.restricted_templates_by_state")
            restricted: dict[str, tuple[str, ...]] | None = None
            if isinstance(raw_restricted, Mapping):
                restricted = {
                    str(k): tuple(str(v) for v in cast(list[object] | tuple[object, ...], vals))
                    for k, vals in cast(Mapping[object, object], raw_restricted).items()
                    if isinstance(vals, list | tuple)
                }
            return BuildCriteriaState(
                task=task,
                config=config,
                criteria_set_id=f"CS-{package_id}-v1",
                version=1,
                package_id=package_id,
                jurisdiction_profile_id=ctx.jurisdiction.id,
                policy_doc_hashes=doc_hashes,
                restricted_by_state=restricted,
            )
        if not isinstance(task, AssessVendorsTask):
            raise TypeError("Pre-qualification tool received an unexpected task")
        _, repo = assessment_repo(ctx)
        scope_id = ctx.store.write_scope
        try:
            criteria = repo.get_frozen_criteria_set(task.criteria_set_id, scope_id=scope_id)
        except PolicyBlocked:
            return self.policy_blocked(ctx, "A frozen criteria set is required")
        if criteria.hash != task.criteria_set_hash or criteria.package_id != ctx.request.package_id:
            return self.policy_blocked(
                ctx, "The criteria set must match the expected hash and package"
            )
        await repo.mark_first_vendor_read(task.criteria_set_id, ctx.clock.now(), scope_id=scope_id)
        vendor_scopes = {
            vendor.company_id: frozenset(
                {
                    scope_id,
                    *(
                        ctx.docs.document(doc_id).scope_id
                        for doc_id in vendor.document_ids
                        if doc_id in ctx.request.document_ids
                    ),
                }
            )
            for vendor in task.vendors
        }
        return assessment_state(ctx, task, criteria, vendor_scopes=vendor_scopes)

    async def post_core(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> CoreOutcome:
        if isinstance(outcome.data, BuildCriteriaState):
            if outcome.data.has_unmapped or outcome.data.has_restricted:
                outcome.gates.append(
                    GateEffect(
                        "PQ-19" if outcome.data.has_restricted else "PQ-J1",
                        "needs_human",
                    )
                )
            elif not outcome.findings:
                outcome.gates.append(GateEffect("PQ-J1", "abstained"))
            return outcome
        if isinstance(outcome.data, AssessmentState):
            for err in outcome.data.live_errors:
                outcome.gates.append(
                    GateEffect(
                        "PQ-16",
                        "partial" if outcome.findings else "abstained",
                        error=err,
                    )
                )
        if not outcome.findings:
            outcome.gates.append(
                GateEffect("PQC-15" if tool == "prequal.check_expiry" else "PQ-2", "abstained")
            )
        elif isinstance(outcome.data, AssessmentState):
            assessments = [item for item in outcome.findings if item.type == "criterion_result"]
            total = len(outcome.data.task.vendors) * sum(
                not criterion.info_only for criterion in outcome.data.criteria.criteria
            )
            if (
                len(assessments) < total
                or outcome.data.task.registry_checks.enabled
                or outcome.data.task.restrict_mode != "none"
                or any(check.check_id == "PQ-10" for check in outcome.checks_run)
            ):
                outcome.gates.append(GateEffect("PQ-2", "partial"))
        if outcome.findings:
            try:
                staleness = ctx.store.repo(Staleness)
            except RuntimeError:
                staleness = None
            if isinstance(staleness, Staleness):
                cs_id = (
                    outcome.data.criteria.criteria_set_id
                    if isinstance(outcome.data, AssessmentState)
                    else None
                )
                cs_hash = (
                    outcome.data.criteria.hash
                    if isinstance(outcome.data, AssessmentState)
                    else None
                )
                await record_prequal_edges(
                    staleness,
                    ctx,
                    outcome.findings,
                    outcome.evidence,
                    criteria_set_id=cs_id,
                    criteria_set_hash=cs_hash,
                )
        return outcome

    def assemble(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> Envelope:
        if outcome.status != "blocked" and outcome.findings:
            outcome.handoff_requests.extend(build_review_handoff(outcome.findings))
            if (
                isinstance(outcome.data, AssessmentState)
                and ctx.depth == 0
                and outcome.data.task.candidate_floor
            ):
                summaries: list[VendorScreenSummaryPayload] = []
                summary_ids: list[str] = []
                for finding in outcome.findings:
                    if finding.type == "vendor_screen_summary":
                        summaries.append(VendorScreenSummaryPayload.model_validate(finding.payload))
                        summary_ids.append(finding.finding_id)
                anchor = outcome.data.task.candidate_region
                if anchor is None and outcome.data.criteria.work_states:
                    anchor = Region(
                        country="US",
                        iso_3166_2=f"US-{outcome.data.criteria.work_states[0]}",
                    )
                if anchor is not None:
                    followup = build_discovery_followup(
                        summaries,
                        outcome.data.criteria,
                        anchor=anchor,
                        candidate_floor=outcome.data.task.candidate_floor,
                        summary_finding_ids=summary_ids,
                    )
                    if followup is not None:
                        outcome.handoff_requests.append(followup)
        return super().assemble(tool, outcome, ctx)


_PQ_AGENT_SPEC = AgentSpec(
    role=RoleAlias.MID,
    claim_role=RoleAlias.MID,
    prompts=PQ_PROMPTS,
    claim_model=None,
    free_id_keys=frozenset({"expr_id", "source_id"}),
)
register_agent_spec("vendor_prequalification", _PQ_AGENT_SPEC)
for _pq_phase in ("assess_vendors", "build_criteria_set"):
    register_agent_spec("vendor_prequalification", _PQ_AGENT_SPEC, phase=_pq_phase)
