"""PIPELINES: fixed code steps per tool; there is no agentic mode (DOC3-private_deployment
§P.3.9, R-DP-1: the toolset is empty, so the shell always selects `PipelineRunner`).

"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from amber.core.agent.pipeline import PipelineSpec, Step

__all__ = ["AUDIT_RUN", "CHECK_PROFILE", "COMPARE_RUNS", "PIPELINES"]

CHECK_PROFILE: Final = "deployment.check_profile"
AUDIT_RUN: Final = "deployment.audit_run"
COMPARE_RUNS: Final = "deployment.compare_runs"

PIPELINES: Final[Mapping[str, PipelineSpec]] = {
    CHECK_PROFILE: PipelineSpec(
        steps=(
            Step("load", "code:steps.check_profile.load"),
            Step("invariants", "code:steps.check_profile.invariants"),
            Step("registry", "code:steps.check_profile.model_registry"),
            Step("posture", "code:steps.check_profile.posture"),
            Step("manifests", "code:steps.check_profile.manifests"),
        )
    ),
    AUDIT_RUN: PipelineSpec(
        steps=(
            Step("resolve", "code:steps.audit_run.resolve"),
            Step("chain", "code:steps.audit_run.chain"),
            Step("join", "code:steps.audit_run.join"),
            Step("group", "code:steps.audit_run.group_rows"),
            Step("canary", "code:steps.audit_run.canaries"),
            Step("secret", "code:steps.audit_run.secrets"),
            Step("capture", "code:steps.audit_run.capture"),
            Step("anomaly", "code:steps.audit_run.anomalies"),
        )
    ),
    COMPARE_RUNS: PipelineSpec(
        steps=(
            Step("load", "code:steps.compare_runs.load"),
            Step("align", "code:steps.compare_runs.align"),
            Step("metrics", "code:steps.compare_runs.metrics"),
            Step("bootstrap", "code:steps.compare_runs.bootstrap"),
            Step("flags", "code:steps.compare_runs.flags"),
            Step("report", "code:steps.compare_runs.report"),
        )
    ),
}
