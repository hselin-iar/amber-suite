"""RT-04 offline / telemetry-off variables: `api`'s own environment holds every
`posture.required_env` name with its value; in `private` every probe also lists its required
variables as present (names only, never values)."""

from __future__ import annotations

from typing import Any, cast

from amber.deployment import ids
from amber.deployment.models import PostureInputs, PostureResult
from amber.deployment.posture import facts_text, private_only
from amber.deployment.posture.probes import PROBE_SERVICES, any_stale, earliest, read_probe


def check(inputs: PostureInputs) -> PostureResult:
    missing = sorted(k for k, v in inputs.required_env.items() if inputs.environ.get(k) != v)
    facts: dict[str, object] = {
        "api_env_required": len(inputs.required_env),
        "api_env_missing": missing,
    }
    observed: dict[str, str | int | bool] = {"api_env_missing": len(missing)}
    detail = "api_env_missing" if missing else ""
    fresh_until = None
    stale = False
    if private_only(inputs):
        files = [
            read_probe(inputs.probe_dir, s, now=inputs.now, max_age_s=inputs.probe_max_age_s)
            for s in PROBE_SERVICES
        ]
        fresh_until = earliest(files)
        stale = any_stale(files)
        for service, f in zip(PROBE_SERVICES, files, strict=True):
            env = cast("dict[str, Any]", f.data.get("env_present", {})) if f.fresh else {}
            absent = sorted(k for k, v in env.items() if v is not True)
            facts[f"{service}_probe"] = f.state
            facts[f"{service}_env_absent"] = absent
            observed[f"{service}_probe"] = f.state
            if not detail and not f.fresh:
                detail = f"{service}_probe_{f.state}"
            elif not detail and (absent or not env):
                detail = f"{service}_env_missing"
    return PostureResult(
        check_id=ids.RT_04,
        result="fail" if detail else "pass",
        detail=detail or "env_ok",
        source_kind="probe",
        source_text=facts_text(ids.RT_04, facts),
        observed=observed,
        fresh_until=fresh_until,
        stale=stale,
    )
