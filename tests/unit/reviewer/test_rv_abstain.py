"""RC-17 truth table (`rules/abstain.py`, §P.6, E15, E17, E20)."""

from __future__ import annotations

import pytest

from amber.specialists.reviewer.rules import abstain, gates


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
