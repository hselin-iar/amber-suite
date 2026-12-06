"""Host facts: `${AMBER_HOME}/hostfacts/{edge_rule,compose_ps,runtime}.json`, written by the
host scripts (`deploy/egress/hostfacts.sh`, `edge_rule.sh status`; §P.3.10). Max age is the rule
pack's `posture.hostfacts_max_age_s` (RT-10: stale fails closed).

Schemas read here: `edge_rule.json` = `{ts, backend, rule_present, subnet, drop_packets,
log_packets, docker_version}` (§P.3.10); `compose_ps.json` = `{ts, services: [docker compose ps
--format json objects]}`; `runtime.json` = `{ts, runtime}` with a `Runtime` value. The last two
are not spelled out in DOC3 and are fixed here for the 12e host scripts.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any, Final, cast, get_args

from amber.core.contract.tasks.deployment import Runtime
from amber.deployment.posture.probes import FactFile, read_fact_file

__all__ = ["COMPOSE_PS", "EDGE_RULE", "RUNTIME", "read_hostfact"]

EDGE_RULE: Final = "edge_rule"
COMPOSE_PS: Final = "compose_ps"
RUNTIME: Final = "runtime"


def _edge_rule(data: Mapping[str, Any]) -> bool:
    return isinstance(data.get("rule_present"), bool) and isinstance(data.get("backend"), str)


def _compose_ps(data: Mapping[str, Any]) -> bool:
    services = data.get("services")
    if not isinstance(services, list):
        return False
    for raw in cast("list[Any]", services):
        if not isinstance(raw, dict):
            return False
        svc = cast("dict[str, Any]", raw)
        # `"Publishers": null` (or absent) means the service publishes no port.
        publishers = svc.get("Publishers")
        if not isinstance(svc.get("Service"), str) or not isinstance(
            publishers, (list, type(None))
        ):
            return False
    return True


def _runtime(data: Mapping[str, Any]) -> bool:
    return data.get("runtime") in get_args(Runtime)


_VALID = {EDGE_RULE: _edge_rule, COMPOSE_PS: _compose_ps, RUNTIME: _runtime}


def read_hostfact(hostfacts_dir: Path, name: str, *, now: datetime, max_age_s: float) -> FactFile:
    return read_fact_file(
        hostfacts_dir / f"{name}.json", now=now, max_age_s=max_age_s, valid=_VALID[name]
    )
