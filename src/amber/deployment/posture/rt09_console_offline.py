"""RT-09 console offline + no exporter: the CI result file `reports/gates/console_offline.json`
(`{"passed": true}`, Playwright with the network off) exists and passed, and the profile has no
OTel exporter endpoint and no sink. A missing or unreadable result file fails."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Final, cast

from amber.deployment import ids
from amber.deployment.models import PostureInputs, PostureResult
from amber.deployment.posture import facts_text

RESULT_FILE: Final = Path("reports") / "gates" / "console_offline.json"


def _ci_passed(root: Path) -> str:
    try:
        raw: Any = json.loads((root / RESULT_FILE).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return "missing"
    except (OSError, ValueError):
        return "invalid"
    if not isinstance(raw, dict):
        return "invalid"
    passed = cast("dict[str, Any]", raw).get("passed")
    if not isinstance(passed, bool):
        return "invalid"
    return "passed" if passed else "failed"


def check(inputs: PostureInputs) -> PostureResult:
    tel = inputs.profile.file.telemetry
    exporter_off = tel.otel_endpoint is None and not tel.sinks
    ci = _ci_passed(inputs.config_root.parent)
    if not exporter_off:
        detail = "exporter_configured"
    elif ci != "passed":
        detail = f"console_offline_{ci}"
    else:
        detail = ""
    return PostureResult(
        check_id=ids.RT_09,
        result="fail" if detail else "pass",
        detail=detail or "console_offline_ok",
        source_kind="profile",
        source_text=facts_text(
            ids.RT_09,
            {"exporter_off": exporter_off, "sinks": len(tel.sinks), "console_offline": ci},
        ),
        observed={"exporter_off": exporter_off, "console_offline": ci},
    )
