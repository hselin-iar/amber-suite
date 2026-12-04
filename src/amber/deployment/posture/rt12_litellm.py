"""RT-12 LiteLLM supply-chain gate, runtime part: no `litellm` distribution is installed in this
interpreter (the CI part scans `uv tree` and the lockfile, `test_no_litellm`)."""

from __future__ import annotations

from importlib import metadata
from typing import Final

from amber.deployment import ids
from amber.deployment.models import PostureInputs, PostureResult
from amber.deployment.posture import facts_text

BANNED: Final = "litellm"


def installed(name: str) -> bool:
    try:
        metadata.distribution(name)
    except metadata.PackageNotFoundError:
        return False
    return True


def check(inputs: PostureInputs) -> PostureResult:
    present = installed(BANNED)
    return PostureResult(
        check_id=ids.RT_12,
        result="fail" if present else "pass",
        detail="litellm_installed" if present else "litellm_absent",
        source_kind="probe",
        source_text=facts_text(ids.RT_12, {"service": "api", "litellm_present": present}),
        observed={"litellm_present": present},
    )
