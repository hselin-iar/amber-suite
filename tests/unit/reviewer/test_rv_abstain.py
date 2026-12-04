"""RC-17 truth table (`rules/abstain.py`, §P.6, E15, E17, E20); RC-18 and E11 (10f)."""

from __future__ import annotations

from typing import Any, cast

import pytest

from amber.core.agent import CoreOutcome
from amber.core.contract.finding import Confidence, Finding
from amber.specialists.reviewer.findings import FindingFactory
from amber.specialists.reviewer.models import RunState
from amber.specialists.reviewer.outcomes import record_outcome
from amber.specialists.reviewer.rules import RULEPACK, abstain, gates


@pytest.mark.parametrize(
    ("verdict", "blocking", "negative", "expected"),
    [
        ("supported", False, 2, False),
        ("supported", True, 2, True),
        ("not_supported", False, 2, True),
        ("partial", False, 2, True),
        ("inconsistent", False, 2, True),
        ("cannot_assess", True, 2, False),
        (None, True, 2, False),
        ("not_supported", False, 1, False),  # trials.negative 1: no second trial configured
    ],
)
def test_needs_second_trial(
    verdict: str | None, blocking: bool, negative: int, expected: bool
) -> None:
    got = abstain.needs_second_trial(verdict, target_blocking=blocking, trials_negative=negative)
    assert got is expected


BASE = {
    "submitted": True,
    "verdict": "not_supported",
    "minted": 1,
    "budget_cut": False,
    "format_failed": False,
}


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({}, None),
        ({"format_failed": True}, "cannot_assess"),
        ({"submitted": False}, "cannot_assess"),
        ({"submitted": False, "budget_cut": True}, "budget_exhausted"),
        ({"minted": 0}, "own_quote_failed_v2"),
        ({"verdict": "cannot_assess"}, "cannot_assess"),
        ({"second_wanted": True, "second_verdict": "not_supported"}, None),
        ({"second_wanted": True, "second_verdict": "supported"}, "trials_disagree"),
        ({"second_wanted": True, "second_verdict": "partial"}, "trials_disagree"),
        ({"second_wanted": True, "second_verdict": None}, "cannot_assess"),
        ({"second_wanted": True, "second_cut": True}, "budget_exhausted"),
        ({"second_verdict": "supported"}, None),  # a trial nobody asked for never counts
    ],
)
def test_on_quote_or_trials(change: dict[str, object], expected: str | None) -> None:
    assert abstain.on_quote_or_trials(**(BASE | change)) == expected  # type: ignore[arg-type]


def test_gate_recompute_matches_for_trial_params() -> None:
    """The RC-17 computed evidence (`rv.gate.v1`) re-derives the second-trial outcome."""
    params = {"rule_id": "RC-17", **BASE, "second_wanted": True, "second_verdict": "supported"}
    assert gates.gate_reason(params) == "trials_disagree"
    old = {"rule_id": "RC-17", **BASE}  # evidence recorded before 10c has no trial keys
    assert gates.gate_reason(old) == "None"


# --- RC-18 (model unavailable) and E11 (snapshot page missing) ---------------------------------


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [(False, False, None), (True, False, "model_unavailable"), (False, True, "model_unavailable")],
)
def test_on_model_unavailable(first: bool, second: bool, expected: str | None) -> None:
    got = abstain.on_model_unavailable(first_unavailable=first, second_unavailable=second)
    assert got == expected
    params = {"rule_id": "RC-18", "first_unavailable": first, "second_unavailable": second}
    assert gates.gate_reason(params) == str(expected)


@pytest.mark.parametrize(
    ("offline", "cited", "readable", "expected"),
    [
        (True, 1, 0, "snapshot_page_missing"),
        (True, 2, 1, "snapshot_page_missing"),
        (True, 1, 1, None),
        (True, 0, 0, None),  # no web page cited
        (False, 1, 0, None),  # ONLINE: not a snapshot question
    ],
)
def test_snapshot_page_reason(
    offline: bool, cited: int, readable: int, expected: str | None
) -> None:
    got = gates.snapshot_page_reason(offline=offline, web_cited=cited, web_readable=readable)
    assert got == expected
    params = {"rule_id": "E11", "offline": offline, "web_cited": cited, "web_readable": readable}
    assert gates.gate_reason(params) == str(expected)


def _inconclusive(reason: str, severity: Any) -> Finding:
    payload: dict[str, Any] = {
        "check_kind": "source_support",
        "rubric_version": "rc-rubric-0.3",
        "target_specialist": "lead_time_prediction",
        "target_type": "lead_time_estimate",
        "target_subject_key": "SK-T",
        "target_output_hash": "h",
        "reason": reason,
        "verdicts_seen": [],
        "heterogeneity": "same_model",
    }
    return FindingFactory().build(
        "review_inconclusive",
        payload,
        statement="s",
        severity=severity,
        confidence=Confidence(band="low", kind="judgment", calibration="uncalibrated", method="m"),
        evidence_ids=["E-1"],
        target_finding_ids=["F-T"],
        reviewer_role="estimator",
    )


@pytest.mark.parametrize("severity", ["review", "blocking"])
def test_record_outcome_rc18_is_a_review_challenge_blocking_for_a_blocking_target(
    severity: str,
) -> None:
    state = RunState()
    finding = _inconclusive("model_unavailable", severity)
    got = record_outcome(
        state,
        finding,
        item_id="F-T:source_support",
        check_kind="source_support",
        target_ids=["F-T"],
        owner_role="estimator",
    )
    assert got == "inconclusive"
    assert state.fired == {"RC-18"}
    (item,) = state.open_items
    assert item.reason_code == "REVIEW_CHALLENGE"
    assert item.blocking is (severity == "blocking")
    assert item.owner_role == "estimator"
    assert "not reviewed by the model; check this finding against its evidence" in (
        item.question.lower()
    )
    assert item.finding_ids == [finding.finding_id, "F-T"]


def test_record_outcome_rc17_inconclusive_is_unchanged() -> None:
    state = RunState()
    record_outcome(
        state,
        _inconclusive("cannot_assess", "review"),
        item_id="F-T:source_support",
        check_kind="source_support",
        target_ids=["F-T"],
        owner_role="estimator",
    )
    assert state.fired == {"RC-17"}
    (item,) = state.open_items
    assert (item.reason_code, item.blocking) == ("EVIDENCE_INSUFFICIENT", False)


def test_rc18_makes_the_run_needs_human_even_without_a_blocking_item() -> None:
    state = RunState()
    finding = _inconclusive("model_unavailable", "review")
    record_outcome(
        state,
        finding,
        item_id="F-T:source_support",
        check_kind="source_support",
        target_ids=["F-T"],
        owner_role="estimator",
    )
    outcome = CoreOutcome(data=state, findings=[finding], open_items=list(state.open_items))
    assert RULEPACK.apply(outcome, cast(Any, None)).status == "needs_human"
    # the same inconclusive finding without RC-18 abstains
    plain = CoreOutcome(data=RunState(), findings=[finding])
    assert RULEPACK.apply(plain, cast(Any, None)).status == "abstained"
