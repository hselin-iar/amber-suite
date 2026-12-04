"""Runtime posture checks RT-01..RT-12 (DOC3-private_deployment §P.3.5; DOC2-PD §S.4).

Each `rtNN_*.check(inputs) -> PostureResult` is pure over `PostureInputs`: facts come from the
loaded profile, the process, probe files (`probes.py`) and host-facts files (`hostfacts.py`).
A missing, stale or invalid fact file never gives `pass` (T-6): the check fails, with
`fresh_until` when the file had a timestamp. `runner.run_runtime_checks` runs them in order.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import cast

from amber.deployment.models import FactKind, PostureInputs, PostureResult

__all__ = ["facts_text", "not_private", "private_only"]


def _fmt(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return ",".join(_fmt(v) for v in cast("Sequence[object]", value)) or "-"
    return "-" if value is None else str(value)


def facts_text(check_id: str, facts: Mapping[str, object]) -> str:
    """Canonical one-line rendering of the facts a check read: `RT-02 key=value ...` in the
    given key order (enumerated values only; the cited artefact text)."""
    return " ".join([check_id, *(f"{k}={_fmt(v)}" for k, v in facts.items())])


def not_private(check_id: str, inputs: PostureInputs, kind: FactKind = "profile") -> PostureResult:
    """`skipped(not_private_profile)` for cloud and hybrid (§P.3.5: the panel is never blank)."""
    p = inputs.profile
    return PostureResult(
        check_id=check_id,
        result="skipped",
        detail="not_private_profile",
        source_kind=kind,
        source_text=facts_text(
            check_id, {"profile_id": p.file.profile_id, "profile_kind": p.file.kind}
        ),
        skipped_reason="not_private_profile",
    )


def private_only(inputs: PostureInputs) -> bool:
    return inputs.profile.file.kind == "private"
