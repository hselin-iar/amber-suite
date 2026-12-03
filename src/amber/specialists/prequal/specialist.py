"""Pre-qualification entry points for the fixed pipeline runner."""

from collections.abc import Mapping, Sequence
from typing import ClassVar

from amber.core.agent import CoreOutcome, GateEffect, PipelineSpec
from amber.core.contract import Envelope, Evidence, Finding, Region, SpecialistId, StrictModel
from amber.core.contract.tasks.prequal import (
    AssessVendorsTask,
    CheckExpiryTask,
    VendorScreenSummaryPayload,
)
from amber.core.specialist import BaseSpecialist, RunContext, ToolEntry, register_specialist
from amber.core.store import ParentRef, Ref, Staleness, output_hash
from amber.specialists.prequal.handoffs import build_discovery_followup, build_review_handoff
from amber.specialists.prequal.pipeline import (
    ASSESS_VENDORS_PIPELINE,
    CHECK_EXPIRY_PIPELINE,
    AssessmentState,
    assessment_repo,
    assessment_state,
)
from amber.specialists.prequal.repo import PolicyBlocked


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

    def pipeline(self, tool: str) -> PipelineSpec:
        if tool == "prequal.assess_vendors":
            return ASSESS_VENDORS_PIPELINE
        return CHECK_EXPIRY_PIPELINE

    async def pre_core(
        self, tool: str, task: StrictModel, ctx: RunContext
    ) -> CheckExpiryTask | AssessmentState | Envelope:
        if isinstance(task, CheckExpiryTask):
            return task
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
        return assessment_state(ctx, task, criteria)

    async def post_core(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> CoreOutcome:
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
