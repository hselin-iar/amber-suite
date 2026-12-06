"""RT-02 no default route: `api` itself (in-process, `/proc/net/route`) has no `00000000` row,
and every container probe reports no default route and an unreachable documentation IP. An
unavailable route table (non-Linux) or a stale probe fails, never skips (§P.3.5)."""

from __future__ import annotations

from amber.deployment import ids
from amber.deployment.models import PostureInputs, PostureResult
from amber.deployment.posture._probe_check import probe_flags
from amber.deployment.posture.probes import api_default_route


def check(inputs: PostureInputs) -> PostureResult:
    route = api_default_route(inputs.api_route_table)
    api_detail = (
        "api_route_table_unavailable" if route is None else "api_default_route" if route else None
    )
    return probe_flags(
        ids.RT_02,
        inputs,
        {"default_route": False, "egress_unreachable": True},
        "route_or_egress_open",
        ("default_route", route, api_detail),
    )
