"""Shared shape of RT-02 / RT-03: one in-process fact of `api` itself, then one boolean fact
per probe service, all fresh and expected."""

from __future__ import annotations

from amber.deployment.models import PostureInputs, PostureResult
from amber.deployment.posture import facts_text, not_private, private_only
from amber.deployment.posture.probes import PROBE_SERVICES, any_stale, earliest, read_probe


def probe_flags(
    check_id: str,
    inputs: PostureInputs,
    expected: dict[str, bool],
    fail_code: str,
    api: tuple[str, object, str | None],
) -> PostureResult:
    """`api` = (fact name, observed value, failure detail or None when the fact holds)."""
    if not private_only(inputs):
        return not_private(check_id, inputs, "probe")
    files = [
        read_probe(inputs.probe_dir, s, now=inputs.now, max_age_s=inputs.probe_max_age_s)
        for s in PROBE_SERVICES
    ]
    api_name, api_value, api_detail = api
    facts: dict[str, object] = {f"api_{api_name}": api_value}
    detail = api_detail or ""
    for service, f in zip(PROBE_SERVICES, files, strict=True):
        facts[f"{service}_probe"] = f.state
        for key, want in expected.items():
            got = f.data.get(key) if f.fresh else None
            facts[f"{service}_{key}"] = got
            if not detail and not f.fresh:
                detail = f"{service}_probe_{f.state}"
            elif not detail and got is not want:
                detail = f"{service}_{fail_code}"
    observed: dict[str, str | int | bool] = {
        f"{s}_probe": f.state for s, f in zip(PROBE_SERVICES, files, strict=True)
    }
    observed[f"api_{api_name}"] = "unavailable" if api_value is None else str(api_value)
    return PostureResult(
        check_id=check_id,
        result="fail" if detail else "pass",
        detail=detail or "all_probes_ok",
        source_kind="probe",
        source_text=facts_text(check_id, facts),
        observed=observed,
        fresh_until=earliest(files),
        stale=any_stale(files),
    )
