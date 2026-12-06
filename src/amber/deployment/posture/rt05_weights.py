"""RT-05 weights present and hashed: every LOCAL registry entry is verified by the PD-14
`WeightsVerifier` (fresh probe of the service behind it, `llm` or `checker`, sha256 equal to the
registry, size/mtime unchanged since the first reading). An entry it cannot verify (zero
placeholder, stale probe) fails the check. `fresh_until` and `stale` cover the `llm` probe and
every other probe service that backs a LOCAL entry (`checker`); the cited text and observed
facts keep the `llm_probe` state only (the golden envelope cites that text)."""

from __future__ import annotations

from urllib.parse import urlsplit

from amber.deployment import ids
from amber.deployment.models import PostureInputs, PostureResult
from amber.deployment.posture import facts_text, not_private, private_only
from amber.deployment.posture.probes import PROBE_SERVICES, any_stale, earliest, read_probe


def check(inputs: PostureInputs) -> PostureResult:
    if not private_only(inputs):
        return not_private(ids.RT_05, inputs, "probe")
    local = [e for e in inputs.profile.file.model_registry if e.location == "LOCAL"]
    aliases = [e.alias for e in local]
    unverified = [a for a in aliases if not inputs.weights_verified(a)]
    hosts = {urlsplit(e.base_url).hostname for e in local}
    services = [s for s in PROBE_SERVICES if s == "llm" or s in hosts]
    files = [
        read_probe(inputs.probe_dir, s, now=inputs.now, max_age_s=inputs.probe_max_age_s)
        for s in services
    ]
    ok = bool(aliases) and not unverified
    states = {f"{s}_probe": f.state for s, f in zip(services, files, strict=True)}
    return PostureResult(
        check_id=ids.RT_05,
        result="pass" if ok else "fail",
        detail="weights_verified"
        if ok
        else ("no_local_entries" if not aliases else "weights_unverified"),
        source_kind="probe",
        source_text=facts_text(
            ids.RT_05,
            {
                "llm_probe": states["llm_probe"],
                "entries_checked": len(aliases),
                "unverified": unverified,
            },
        ),
        observed={
            "llm_probe": states["llm_probe"],
            "entries_checked": len(aliases),
            "entries_unverified": len(unverified),
        },
        fresh_until=earliest(files),
        stale=any_stale(files),
    )
