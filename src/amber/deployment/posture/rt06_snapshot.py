"""RT-06 snapshot present: `private` runs need `mode=OFFLINE_SNAPSHOT` and a `snapshot_id` whose
manifest hash is verified. The run context exposes no snapshot manifest hash
(`RegistryReader` has `sources()`/`query()` only), so a present snapshot is still `fail`
(`snapshot_hash_unverifiable`) until core provides one: unknown posture never passes."""

from __future__ import annotations

from amber.deployment import ids
from amber.deployment.models import PostureInputs, PostureResult
from amber.deployment.posture import facts_text, not_private, private_only


def check(inputs: PostureInputs) -> PostureResult:
    if not private_only(inputs):
        return not_private(ids.RT_06, inputs)
    if inputs.request_mode != "OFFLINE_SNAPSHOT":
        detail = "mode_not_offline_snapshot"
    elif inputs.snapshot_id is None:
        detail = "snapshot_missing"
    else:
        detail = "snapshot_hash_unverifiable"
    return PostureResult(
        check_id=ids.RT_06,
        result="fail",
        detail=detail,
        source_kind="profile",
        source_text=facts_text(
            ids.RT_06,
            {
                "web_mode": inputs.profile.file.web_mode,
                "request_mode": inputs.request_mode,
                "snapshot_id_present": inputs.snapshot_id is not None,
            },
        ),
        observed={"snapshot_id_present": inputs.snapshot_id is not None},
    )
