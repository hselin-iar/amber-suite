"""RT-10 `edge` egress drop present (Linux host): host facts `edge_rule.json` with
`rule_present: true`. Docker Desktop and native runtimes are `skipped` with their reason (the
claim rests on the network-off run plus capture). The runtime comes from the profile when it
names one, else from host facts `runtime.json`; a missing, stale or invalid file fails closed."""

from __future__ import annotations

from amber.deployment import ids
from amber.deployment.models import PostureInputs, PostureResult, SkippedReason
from amber.deployment.posture import facts_text, not_private, private_only
from amber.deployment.posture.hostfacts import EDGE_RULE, RUNTIME, read_hostfact

_SKIP: dict[str, SkippedReason] = {
    "docker_desktop_wsl2": "docker_desktop",
    "native": "native_runtime",
}


def check(inputs: PostureInputs) -> PostureResult:
    if not private_only(inputs):
        return not_private(ids.RT_10, inputs, "hostfact")
    max_age = inputs.hostfacts_max_age_s
    runtime: object = inputs.profile.file.runtime
    rt_state = "profile"
    fresh_until = None
    stale = False
    if runtime == "any":
        rf = read_hostfact(inputs.hostfacts_dir, RUNTIME, now=inputs.now, max_age_s=max_age)
        rt_state, fresh_until = rf.state, rf.fresh_until
        stale = rf.state == "stale"
        runtime = rf.data.get("runtime") if rf.fresh else None
    facts: dict[str, object] = {"runtime": runtime, "runtime_source": rt_state}
    reason = _SKIP.get(str(runtime))
    if reason is not None:
        return PostureResult(
            check_id=ids.RT_10,
            result="skipped",
            detail=reason,
            source_kind="hostfact",
            source_text=facts_text(ids.RT_10, facts),
            observed={"runtime": str(runtime)},
            skipped_reason=reason,
            fresh_until=fresh_until,
        )
    if runtime is None:
        detail = f"runtime_{rt_state}"
        observed: dict[str, str | int | bool] = {"runtime_facts": rt_state}
    else:
        ef = read_hostfact(inputs.hostfacts_dir, EDGE_RULE, now=inputs.now, max_age_s=max_age)
        fresh_until = ef.fresh_until
        stale = stale or ef.state == "stale"
        present = ef.data.get("rule_present") if ef.fresh else None
        facts |= {
            "edge_rule": ef.state,
            "backend": ef.data.get("backend") if ef.fresh else None,
            "rule_present": present,
        }
        observed = {"edge_rule": ef.state, "rule_present": present is True}
        if not ef.fresh:
            detail = f"edge_rule_{ef.state}"
        elif present is not True:
            detail = "edge_rule_absent"
        else:
            detail = ""
    return PostureResult(
        check_id=ids.RT_10,
        result="fail" if detail else "pass",
        detail=detail or "edge_rule_present",
        source_kind="hostfact",
        source_text=facts_text(ids.RT_10, facts),
        observed=observed,
        fresh_until=fresh_until,
        stale=stale,
    )
