"""Pre-qualification entry points for the fixed pipeline runner."""

from collections.abc import Mapping
from typing import ClassVar

from amber.core.agent import CoreOutcome, GateEffect, PipelineSpec
from amber.core.contract import Envelope, SpecialistId, StrictModel
from amber.core.contract.tasks.prequal import AssessVendorsTask, CheckExpiryTask
from amber.core.specialist import BaseSpecialist, RunContext, ToolEntry, register_specialist
from amber.core.tools import ToolSet
from amber.specialists.prequal.pipeline import (
    ASSESS_VENDORS_PIPELINE,
    CHECK_EXPIRY_PIPELINE,
    AssessmentState,
    assessment_repo,
    assessment_state,
)
from amber.specialists.prequal.repo import PolicyBlocked
from amber.specialists.prequal.tools import build_toolset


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

    def toolset(self, ctx: RunContext) -> ToolSet:
        return build_toolset(ctx)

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
        return outcome
