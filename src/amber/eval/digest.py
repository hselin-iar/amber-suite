"""`outcome_digest(finding)`: what a finding concluded, without ids or evidence.

DOC3-private_deployment §P.2.7 names `amber.deployment.outcome_digest`; A12/A13 own that module.
Until it exists the harness computes the digest here, and `compare_runs` will re-export or
replace it (`test_seam_eval.py` checks both sides agree).

# TODO(A12): move to `amber.deployment.outcome_digest` and import it from there.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from amber.core.contract.finding import Finding

__all__ = ["outcome_digest"]


def outcome_digest(finding: Finding) -> str:
    body: dict[str, Any] = {
        "type": finding.type,
        "severity": finding.severity,
        "values": sorted(
            (
                {"field": v.field, "value": v.value, "unit": v.unit, "status": v.status}
                for v in finding.values
            ),
            key=lambda d: (d["field"], json.dumps(d["value"], sort_keys=True, default=str)),
        ),
    }
    raw = json.dumps(body, sort_keys=True, separators=(",", ":"), default=str)
    return "sha256:" + hashlib.sha256(raw.encode()).hexdigest()
