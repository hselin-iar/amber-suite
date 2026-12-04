"""fixtures/deployment golden files validate against the contract (DOC3-private_deployment §P.11
Contract: request/envelope per tool, the eval-harness file seam, the parity report, CR-03)."""

from __future__ import annotations

from pathlib import Path

import pytest

from amber.core.contract.base import StrictModel
from amber.core.contract.decisions import HumanDecision
from amber.core.contract.envelope import Envelope, Request
from amber.core.contract.tasks import deployment as dp

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "deployment"
TASKS: dict[str, type[StrictModel]] = {
    "check_profile": dp.CheckProfileTask,
    "audit_run": dp.AuditRunTask,
    "compare_runs": dp.CompareRunsTask,
}


@pytest.mark.parametrize("tool", sorted(TASKS))
def test_request_fixture_validates(tool: str) -> None:
    req = Request.model_validate_json((FIXTURES / f"{tool}.request.json").read_bytes())
    TASKS[tool].model_validate(req.task)


@pytest.mark.parametrize("tool", ["check_profile", "audit_run"])
def test_envelope_fixture_payloads_validate(tool: str) -> None:
    env = Envelope.model_validate_json((FIXTURES / f"{tool}.envelope.json").read_bytes())
    assert env.findings
    for finding in env.findings:
        dp.PAYLOAD_MODELS[finding.type].model_validate(finding.payload)
    assert env.handoff_requests == []


def test_eval_file_seam_fixtures_validate() -> None:
    manifest = dp.EvalRunManifest.model_validate_json(
        (FIXTURES / "eval_run.manifest.json").read_bytes()
    )
    case = dp.EvalCaseResult.model_validate_json((FIXTURES / "eval_run.case.json").read_bytes())
    assert case.eval_run_id == manifest.eval_run_id
    assert case.profile_hash == manifest.profile_hash


def test_parity_report_fixture_validates() -> None:
    report = dp.ParityReport.model_validate_json((FIXTURES / "parity_report.json").read_bytes())
    assert report.rows


def test_policy_change_decision_fixture_validates() -> None:
    decision = HumanDecision.model_validate_json(
        (FIXTURES / "policy_change.decision.json").read_bytes()
    )
    assert isinstance(decision.payload(), dp.PolicyChangePayload)
