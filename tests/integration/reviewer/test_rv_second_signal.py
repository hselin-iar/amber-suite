"""RC-19 / RC-20 with the fake checker (DOC3-RC §P.3.5 step 4, E33, E34): the checker is a second
signal on `source_support` only; it never decides, and its disagreement carries the rule-pack
severity `severity.reviewer_disagreement_rc19` (D-6)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from amber.core.contract.tasks.reviewer import DisagreementPayload
from amber.core.llm import ReplayTransport
from tests.fakes.checker import FakeChecker
from tests.integration.reviewer.rv_model_harness import (
    FIXTURES,
    CheckerRouter,
    ModelRun,
    gateway_over,
    replay_gateway,
    run_model_tool,
)
from tests.integration.reviewer.rv_replays import (
    OWN_LEAD,
    SCENARIOS,
    T1,
    profile_id,
    run_scenario,
)

NAME = "rf_pipeline_checker_disagrees"


async def _replay(name: str = NAME) -> ModelRun:
    gateway, replay = replay_gateway(name, profile_id(name))
    run = await run_scenario(name, gateway)
    assert replay.remaining == 0
    return run


@pytest.mark.asyncio
async def test_disagreement_routes_to_human() -> None:
    """E34: reviewer supported, checker unsupported -> reviewer_disagreement (RC-19); the
    reviewer's own verdict is shown, not changed; no source_mismatch from the checker alone."""
    env = (await _replay()).envelope
    (finding,) = env.findings
    assert finding.type == "reviewer_disagreement"
    payload = DisagreementPayload.model_validate(finding.payload)
    assert (payload.reviewer_verdict, payload.checker_label, payload.rule_id) == (
        "supported",
        "unsupported",
        "RC-19",
    )
    assert payload.second_signal.checker_id == "minicheck-flan-t5-large"
    assert payload.second_signal.claim_sentences == 1
    # DOC3 D-6: the rule-pack value `severity.reviewer_disagreement_rc19` (default blocking)
    assert finding.severity == "blocking"
    assert finding.target_finding_ids == [T1]
    assert finding.evidence_ids == [OWN_LEAD]
    assert not any(f.type == "source_mismatch" for f in env.findings)
    (item,) = env.open_items
    assert item.reason_code == "REVIEW_CHALLENGE"
    assert "RC-19" in env.review.reason_codes
    assert "RC-2" not in env.review.reason_codes


@pytest.mark.asyncio
async def test_rc19_severity_is_the_rule_pack_value() -> None:
    """D-6: `severity.reviewer_disagreement_rc19` may be set to `review` (checker noise)."""
    s = SCENARIOS[NAME]
    gateway, replay = replay_gateway(NAME, profile_id(NAME))
    run = await run_model_tool(
        s.store(),
        s.task,
        tool=s.tool,
        mode=s.mode,
        llm=gateway,
        private=s.private,
        settings={**(s.settings or {}), "severity.reviewer_disagreement_rc19": "review"},
    )
    assert replay.remaining == 0
    (finding,) = run.envelope.findings
    assert (finding.type, finding.severity) == ("reviewer_disagreement", "review")


def _interactions() -> list[dict[str, Any]]:
    return json.loads((FIXTURES / f"{NAME}.json").read_text(encoding="utf-8"))["interactions"]


def test_the_checker_call_is_recorded_with_the_atomized_sentence() -> None:
    checks = [i for i in _interactions() if i["request"]["path"] == "/v1/check"]
    (only,) = checks
    assert only["request"]["body"]["claim"] == "The median lead time is 14 weeks."
    assert only["request"]["body"]["evidence_text"] == "Lead time 14 weeks ARO"


@pytest.mark.asyncio
async def test_skip_rules_off_by_default() -> None:
    """`second_signal.enabled` is false in the rule pack: no checker call, no signal."""
    env = (await _replay("rf_pipeline_supported")).envelope
    (finding,) = env.findings
    assert finding.payload.get("second_signal") is None
    assert not any(c.check_id == "RC-20" for c in env.checks_run)


@pytest.mark.asyncio
async def test_checker_down_gives_n_a_and_keeps_the_verdict() -> None:
    """§P.6: checker down -> second_signal n/a, checks_run skipped, verdict unchanged."""
    scenario = SCENARIOS[NAME]
    model_only = ReplayTransport(
        [i for i in _interactions() if i["request"]["path"] != "/v1/check"]
    )
    down = FakeChecker(down=True)
    gateway = gateway_over(CheckerRouter(model_only, down.transport()), profile_id(NAME))
    run = await run_scenario(scenario.name, gateway)
    env = run.envelope
    (finding,) = env.findings
    assert finding.type == "no_challenge_raised"
    assert finding.payload["second_signal"]["label"] == "n/a"
    skipped = [c for c in env.checks_run if c.check_id == "RC-20"]
    assert [c.result for c in skipped] == ["skipped"]
    assert "checker_down" in skipped[0].message
    assert env.status == "complete"


@pytest.mark.skip(
    reason="CI-optional (DOC3-RC §P.13 row 14): needs the real `checker` compose service, which "
    "waits for A12 row 11 (no deploy/ on main); the fake checker covers RC-19/RC-20 above"
)
def test_second_signal_with_the_real_checker_service() -> None:
    raise AssertionError("runs only against the real checker service")
