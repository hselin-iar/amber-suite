"""RT-07 only loopback-published ports: host facts `compose_ps.json` show `ui` published on
`127.0.0.1` only and no other service publishing a port."""

from __future__ import annotations

from typing import Any, Final, cast

from amber.deployment import ids
from amber.deployment.models import PostureInputs, PostureResult
from amber.deployment.posture import facts_text, not_private, private_only
from amber.deployment.posture.hostfacts import COMPOSE_PS, read_hostfact

PUBLISHER: Final = "ui"
LOOPBACK: Final = "127.0.0.1"


def check(inputs: PostureInputs) -> PostureResult:
    if not private_only(inputs):
        return not_private(ids.RT_07, inputs, "hostfact")
    f = read_hostfact(
        inputs.hostfacts_dir, COMPOSE_PS, now=inputs.now, max_age_s=inputs.hostfacts_max_age_s
    )
    published: list[str] = []
    offending: list[str] = []
    services = cast("list[dict[str, Any]]", f.data.get("services", [])) if f.fresh else []
    for svc in services:
        for raw in cast("list[Any]", svc.get("Publishers") or []):
            pub = cast("dict[str, Any]", raw) if isinstance(raw, dict) else {}
            port = pub.get("PublishedPort")
            if not isinstance(port, int) or isinstance(port, bool) or port <= 0:
                continue
            where = f"{svc['Service']}@{pub.get('URL')}:{port}"
            published.append(where)
            if svc["Service"] != PUBLISHER or pub.get("URL") != LOOPBACK:
                offending.append(where)
    detail = "non_loopback_publish" if offending else ""
    if not f.fresh:
        detail = f"compose_ps_{f.state}"
    return PostureResult(
        check_id=ids.RT_07,
        result="fail" if detail else "pass",
        detail=detail or "loopback_only",
        source_kind="hostfact",
        source_text=facts_text(
            ids.RT_07,
            {
                "compose_ps": f.state,
                "services": len(services),
                "published": published,
                "offending": offending,
            },
        ),
        observed={
            "compose_ps": f.state,
            "published_ports": len(published),
            "offending_ports": len(offending),
        },
        fresh_until=f.fresh_until,
        stale=f.state == "stale",
    )
