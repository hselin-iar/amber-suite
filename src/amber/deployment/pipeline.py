"""PIPELINES: fixed code steps per tool; there is no agentic mode (DOC3-private_deployment
§P.3.9, R-DP-1: the toolset is empty, so the shell always selects `PipelineRunner`).

Only `deployment.check_profile` has steps here. `audit_run` (A12 row 10) and `compare_runs`
(row 16) are refused in `pre_core` until their step modules exist; their specs land with them.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from amber.core.agent.pipeline import PipelineSpec, Step

__all__ = ["CHECK_PROFILE", "PIPELINES"]

CHECK_PROFILE: Final = "deployment.check_profile"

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
}
