"""RT-05 weights present and hashed: every LOCAL registry entry is verified by the PD-14
`WeightsVerifier` (fresh `llm` probe, sha256 equal to the registry, size/mtime unchanged since
the first reading). An entry it cannot verify (zero placeholder, `checker` with no defined hash,
stale probe) fails the check."""

from __future__ import annotations

from amber.deployment import ids
from amber.deployment.models import PostureInputs, PostureResult
from amber.deployment.posture import facts_text, not_private, private_only
from amber.deployment.posture.probes import read_probe


def check(inputs: PostureInputs) -> PostureResult:
    if not private_only(inputs):
        return not_private(ids.RT_05, inputs, "probe")
    aliases = [e.alias for e in inputs.profile.file.model_registry if e.location == "LOCAL"]
    unverified = [a for a in aliases if not inputs.weights_verified(a)]
    llm = read_probe(inputs.probe_dir, "llm", now=inputs.now, max_age_s=inputs.probe_max_age_s)
    ok = bool(aliases) and not unverified
    return PostureResult(
        check_id=ids.RT_05,
        result="pass" if ok else "fail",
        detail="weights_verified"
        if ok
        else ("no_local_entries" if not aliases else "weights_unverified"),
        source_kind="probe",
        source_text=facts_text(
            ids.RT_05,
            {"llm_probe": llm.state, "entries_checked": len(aliases), "unverified": unverified},
        ),
        observed={
            "llm_probe": llm.state,
            "entries_checked": len(aliases),
            "entries_unverified": len(unverified),
        },
        fresh_until=llm.fresh_until,
        stale=llm.state == "stale",
    )
