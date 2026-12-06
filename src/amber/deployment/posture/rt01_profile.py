"""RT-01 profile schema + hash + approvals: the profile loaded (schema and static invariants
hold, or the runtime could not exist) and every `decision_ref` resolves to a named human's
`policy_change` decision about that subject (`profile.resolve_decision_ref`)."""

from __future__ import annotations

from amber.deployment import ids
from amber.deployment.models import PostureInputs, PostureResult
from amber.deployment.posture import facts_text


def check(inputs: PostureInputs) -> PostureResult:
    p = inputs.profile
    issues = [f"{r.owner}:{r.issue}" for r in p.decision_refs if r.issue is not None]
    ok = not issues
    return PostureResult(
        check_id=ids.RT_01,
        result="pass" if ok else "fail",
        detail="profile_valid" if ok else "decision_ref_unresolved",
        source_kind="profile",
        source_text=facts_text(
            ids.RT_01,
            {
                "profile_id": p.file.profile_id,
                "profile_hash": p.hash,
                "refs_total": len(p.decision_refs),
                "refs_with_issue": issues,
            },
        ),
        observed={"refs_total": len(p.decision_refs), "refs_with_issue": len(issues)},
    )
