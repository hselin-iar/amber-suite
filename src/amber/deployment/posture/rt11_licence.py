"""RT-11 weights-licence gate: `config/licences.yaml` is readable, every ModelEntry declares a
licence (not empty, not `TBD`, not a `no_public_default` placeholder) and no entry's model id
names a rejected weights item. The image SBOM part runs in CI (`test_licence_gate`), not here."""

from __future__ import annotations

from typing import Any, Final, cast

import yaml

from amber.core.contract.tasks.deployment import PLACEHOLDER_BASIS
from amber.deployment import ids
from amber.deployment.models import PostureInputs, PostureResult
from amber.deployment.posture import facts_text

LICENCES_FILE: Final = "licences.yaml"
_UNDECLARED: Final = frozenset({"", "tbd"})


def _rejected_weights(inputs: PostureInputs) -> list[str] | None:
    try:
        raw: Any = yaml.safe_load((inputs.config_root / LICENCES_FILE).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return None
    if not isinstance(raw, dict):
        return None
    rows: Any = cast("dict[str, Any]", raw).get("rejected") or []
    if not isinstance(rows, list):
        return None
    return [
        str(cast("dict[str, Any]", r)["name"]).lower()
        for r in cast("list[Any]", rows)
        if isinstance(r, dict) and cast("dict[str, Any]", r).get("kind") == "weights"
    ]


def check(inputs: PostureInputs) -> PostureResult:
    entries = inputs.profile.file.model_registry
    rejected = _rejected_weights(inputs)
    undeclared = [
        e.alias
        for e in entries
        if e.licence.strip().lower() in _UNDECLARED or e.licence.startswith(PLACEHOLDER_BASIS)
    ]
    banned = [
        e.alias for e in entries if any(name in e.model_id.lower() for name in rejected or [])
    ]
    if rejected is None:
        detail = "licences_file_unreadable"
    elif banned:
        detail = "licence_rejected"
    elif undeclared:
        detail = "licence_undeclared"
    else:
        detail = ""
    return PostureResult(
        check_id=ids.RT_11,
        result="fail" if detail else "pass",
        detail=detail or "licences_declared",
        source_kind="profile",
        source_text=facts_text(
            ids.RT_11,
            {"entries_checked": len(entries), "undeclared": undeclared, "rejected": banned},
        ),
        observed={
            "entries_checked": len(entries),
            "licences_undeclared": len(undeclared),
            "entries_rejected": len(banned),
        },
    )
