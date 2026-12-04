"""`run_runtime_checks`: RT-01..RT-12 in order over one `PostureInputs`, one
`deployment.posture_checked{check_id, result, profile_hash}` event per check (§P.3.5)."""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from typing import Any, Final

from amber.deployment.models import PostureInputs, PostureResult
from amber.deployment.posture import (
    rt01_profile,
    rt02_route,
    rt03_dns,
    rt04_env,
    rt05_weights,
    rt06_snapshot,
    rt07_ports,
    rt08_gpu,
    rt09_console_offline,
    rt10_edge_drop,
    rt11_licence,
    rt12_litellm,
)

__all__ = ["CHECKS", "POSTURE_EVENT", "run_runtime_checks"]

POSTURE_EVENT: Final = "deployment.posture_checked"

CHECKS: Final[tuple[tuple[str, Callable[[PostureInputs], PostureResult]], ...]] = (
    ("RT-01", rt01_profile.check),
    ("RT-02", rt02_route.check),
    ("RT-03", rt03_dns.check),
    ("RT-04", rt04_env.check),
    ("RT-05", rt05_weights.check),
    ("RT-06", rt06_snapshot.check),
    ("RT-07", rt07_ports.check),
    ("RT-08", rt08_gpu.check),
    ("RT-09", rt09_console_offline.check),
    ("RT-10", rt10_edge_drop.check),
    ("RT-11", rt11_licence.check),
    ("RT-12", rt12_litellm.check),
)


def run_runtime_checks(
    inputs: PostureInputs,
    include: Collection[str] | None = None,
    *,
    emit: Callable[[str, Mapping[str, Any]], None] | None = None,
) -> list[PostureResult]:
    """Every check (or the `include` subset), in RT order."""
    out: list[PostureResult] = []
    for check_id, fn in CHECKS:
        if include is not None and check_id not in include:
            continue
        result = fn(inputs)
        out.append(result)
        if emit is not None:
            emit(
                POSTURE_EVENT,
                {
                    "check_id": check_id,
                    "result": result.result,
                    "profile_hash": inputs.profile.hash,
                },
            )
    return out
