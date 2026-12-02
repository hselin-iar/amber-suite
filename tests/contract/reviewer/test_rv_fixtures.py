"""fixtures/reviewer request and envelope fixtures validate against the locked contract."""

from __future__ import annotations

from pathlib import Path

import pytest

from amber.core.contract.base import StrictModel
from amber.core.contract.envelope import Envelope, Request
from amber.core.contract.tasks.reviewer import (
    ChallengePairwiseTask,
    CheckConsistencyTask,
    ReviewFindingsTask,
    payload_model_for,
)

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "reviewer"
TASKS: dict[str, type[StrictModel]] = {
    "review_findings": ReviewFindingsTask,
    "check_consistency": CheckConsistencyTask,
    "challenge_pairwise": ChallengePairwiseTask,
}


@pytest.mark.parametrize("tool", sorted(TASKS))
def test_request_fixture_validates(tool: str) -> None:
    req = Request.model_validate_json((FIXTURES / f"{tool}.request.json").read_bytes())
    TASKS[tool].model_validate(req.task)


def test_check_consistency_envelope_payloads_validate() -> None:
    env = Envelope.model_validate_json((FIXTURES / "check_consistency.envelope.json").read_bytes())
    assert env.findings
    for f in env.findings:
        payload_model_for(f.type, f.payload["check_kind"]).model_validate(f.payload)
    assert env.handoff_requests == []
