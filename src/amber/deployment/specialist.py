"""DeploymentSpecialist (DOC3-private_deployment §P.3.9): the three tools, an empty ToolSet
(R-DP-1: always `PipelineRunner`), hooks `pre_core` / `assemble`. No policy logic here: the
steps (`steps/`), posture checks (`posture/`) and status rules (`status.py`) compute.

`deployment.audit_run` (A12 row 10) and `deployment.compare_runs` (row 16) are registered and
answer `blocked` (POLICY_BLOCKED, "not built") until their steps exist; never a silent complete.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, ClassVar, Final

from amber.core.agent.pipeline import CoreOutcome, PipelineSpec
from amber.core.contract.base import SpecialistId, StrictModel
from amber.core.contract.envelope import Envelope, ModelRuntime, Review
from amber.core.contract.tasks.deployment import (
    SPECIALIST_ID,
    AuditRunTask,
    CheckProfileTask,
    CompareRunsTask,
)
from amber.core.specialist import (
    BaseSpecialist,
    RulePack,
    RunContext,
    ToolEntry,
    register_specialist,
)
from amber.deployment import artefacts
from amber.deployment.findings import REVIEWER_ROLE
from amber.deployment.pipeline import CHECK_PROFILE, PIPELINES
from amber.deployment.runtime import current_runtime
from amber.deployment.status import DeploymentRules, rule_pack_version
from amber.deployment.steps.check_profile import CheckProfileRun

__all__ = ["DeploymentSpecialist"]

AUDIT_RUN: Final = "deployment.audit_run"
COMPARE_RUNS: Final = "deployment.compare_runs"

_ENDING: Final = "Reports checks run and their results; it never states that a deployment is safe."
DESC_CHECK: Final = (
    "When to use: before a run or after any configuration change, to check the deployment "
    "profile, its invariants, the model registry, runtime posture RT-01..RT-12 and egress "
    "manifests. When not: to ask what a past run sent (use audit_run). " + _ENDING
)
DESC_AUDIT: Final = (
    "When to use: after a run, or when asked whether anything left the deployment. "
    "When not: before a run (use check_profile). " + _ENDING
)
DESC_COMPARE: Final = (
    "When to use: only on two finished runs over identical cases (parity, latency, accuracy). "
    "When not: on runs over different case sets. " + _ENDING
)

NOT_BUILT: Final = {
    AUDIT_RUN: "deployment.audit_run is not built (A12 row 10)",
    COMPARE_RUNS: "deployment.compare_runs is not built (A12 row 16)",
}

MODEL_RUNTIME: Final = ModelRuntime(location="LOCAL", provider="none", model="none", version="n/a")
"""§P.3.9: no model is called by any deployment tool."""


@register_specialist
class DeploymentSpecialist(BaseSpecialist):
    id: ClassVar[SpecialistId] = SPECIALIST_ID
    version: ClassVar[str] = "1.0.0"
    tools: ClassVar[Mapping[str, ToolEntry]] = {
        CHECK_PROFILE: ToolEntry(
            CheckProfileTask,
            (
                "profile_active",
                "profile_invalid",
                "runtime_posture_check",
                "model_registry_mismatch",
            ),
            "small",
            DESC_CHECK,
        ),
        AUDIT_RUN: ToolEntry(
            AuditRunTask,
            (
                "manifest_undeclared_call",
                "egress_blocked",
                "egress_allowed",
                "redaction_applied",
                "model_unavailable_event",
                "audit_log_gap",
                "canary_detected",
                "secret_pattern_detected",
                "capture_discrepancy",
                "anomaly_flag",
                "runtime_posture_check",
            ),
            "small",
            DESC_AUDIT,
        ),
        COMPARE_RUNS: ToolEntry(
            CompareRunsTask, ("parity_metric", "parity_gap"), "medium", DESC_COMPARE
        ),
    }

    def pipeline(self, tool: str) -> PipelineSpec:
        return PIPELINES[tool]

    def rules(self) -> RulePack:
        try:
            config_hash: str | None = current_runtime().rulepack.hash
        except RuntimeError:
            config_hash = None
        return DeploymentRules(rule_pack_version(config_hash))

    async def pre_core(self, tool: str, task: StrictModel, ctx: RunContext) -> Any:
        """Refuse the unbuilt tools and any mode but pipeline; bind the run's system artefacts
        (released in `assemble`). Prices are never read by these tools (price_view unused)."""
        # A run that raised after its pre_core left its binding in this (caller's) context:
        # release it, so its artefacts are discarded and never resolve in scope again.
        artefacts.release_stale()
        if tool in NOT_BUILT:
            return self.policy_blocked(ctx, NOT_BUILT[tool])
        if ctx.mode != "pipeline":
            return self.policy_blocked(ctx, "deployment tools run in pipeline mode only (R-DP-1)")
        assert isinstance(task, CheckProfileTask)
        rt = current_runtime()
        active_id = rt.profile.file.profile_id
        target = task.profile_id or active_id
        return CheckProfileRun(
            task=task,
            rt=rt,
            run_id=ctx.run_id,
            token=artefacts.bind_run(ctx.run_id),
            target_id=target,
            active=target == active_id,
        )

    def assemble(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> Envelope:
        run = outcome.data
        try:
            env = self._envelope(ctx, outcome)
        finally:
            # The shell's verifier (stage 5) has run before assemble (stage 10): the run's
            # artefacts are no longer needed in-process.
            if isinstance(run, CheckProfileRun):
                artefacts.unbind_run(run.token)
                artefacts.release_run(run.run_id)
        blocking = [f for f in env.findings if f.severity == "blocking"]
        if env.status == "blocked" and blocking:
            review = Review(status="REQUIRED", reviewer_role=blocking[0].reviewer_role)
        elif env.status == "blocked" and outcome.verifier_dropped:
            # Every blocking finding was dropped by the verifier: the run still needs a person.
            review = Review(status="REQUIRED", reviewer_role=REVIEWER_ROLE["profile_active"])
        else:
            review = env.review
        return env.model_copy(
            update={
                "model_runtime": MODEL_RUNTIME,
                "review": review,
                "run": env.run.model_copy(update={"prompt_version": "n/a", "mode": "pipeline"}),
            }
        )


artefacts.register_resolver()
