"""`DeploymentRules` (status.py): verifier drops keep their severity (DOC3-private_deployment
§P.3.9). A dropped blocking finding blocks; "No violations" is never said while anything was
dropped."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, cast

from amber.core.agent.pipeline import CoreOutcome
from amber.core.contract.envelope import CheckRun
from amber.deployment.status import DeploymentRules, check_summary


@dataclass
class Data:
    severities: dict[str, str] = field(default_factory=dict[str, str])
    incomplete: list[str] = field(default_factory=list[str])


def _outcome(dropped: list[str], severities: dict[str, str]) -> CoreOutcome:
    rows = [CheckRun(check_id="RT-02", result="fail", location="posture", message="x")]
    return CoreOutcome(data=Data(severities), checks_run=rows, verifier_dropped=dropped)


def _apply(outcome: CoreOutcome) -> CoreOutcome:
    return DeploymentRules("PD-1.1").apply(outcome, cast(Any, None))


def test_dropped_blocking_finding_blocks() -> None:
    out = _apply(_outcome(["F-1"], {"F-1": "blocking"}))
    assert out.status == "blocked"
    assert out.summary == "1 blocking findings in 1 checks run; 1 findings dropped by the verifier."


def test_dropped_finding_of_unknown_severity_fails_closed() -> None:
    assert _apply(_outcome(["F-9"], {})).status == "blocked"


def test_dropped_info_finding_is_partial_and_never_no_violations() -> None:
    out = _apply(_outcome(["F-1"], {"F-1": "info"}))
    assert out.status == "partial"
    assert out.summary is not None
    assert "No violations" not in out.summary


def test_no_drop_no_blocking_is_complete() -> None:
    out = _apply(_outcome([], {}))
    assert (out.status, out.summary) == ("complete", check_summary(0, 1))
