"""Reviewer scorer and §P.10 metrics on hand-made outputs (DOC3-reviewer_challenger §P.13 row 15).

Outputs are built from each case's key rows, then perturbed: a wrong outcome type, a missing or
extra finding, a wrong or omitted field, a false alarm on a clean control, a dropped quote."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

import pytest

from amber.core.contract.envelope import Envelope
from amber.core.contract.finding import Finding
from amber.core.contract.ids import result_id
from amber.eval import splits
from amber.eval.scorers import generic_scorer, get_scorer
from amber.eval.scorers.reviewer import (
    cohen_kappa,
    fleiss_kappa,
    reviewer_scorer,
    row_outcomes,
    score_catch_rate,
    score_false_alarm_rate,
    score_inconclusive_rate,
    score_injection_handling,
    score_mcnemar_a3,
    score_missed_meaning_error_rate,
    score_order_flip_rate,
    score_pass3_fleiss_kappa,
)
from amber.generator.case import Case, GoldRow
from amber.generator.families import get_family, load_families

META = {"agentic_only", "flip_prone", "also_accepted", "verdict_unchanged", "hidden"}


def _generate(name: str, seed: int, params: Mapping[str, object]) -> Case:
    load_families()
    family = get_family(name)
    return family.generate(seed, family.params_model.model_validate(dict(params)))


def _finding(n: int, key: str, ftype: str, payload: Mapping[str, Any]) -> Finding:
    return Finding.model_validate(
        {
            "finding_id": f"F-RV{n:04d}",
            "subject_key": key,
            "type": ftype,
            "statement": "s",
            "severity": "review",
            "values": [],
            "confidence": {
                "band": "high",
                "kind": "extraction",
                "calibration": "uncalibrated",
                "method": "m",
            },
            "evidence_ids": ["EV-1"],
            "payload": dict(payload),
        }
    )


def _answer(row: GoldRow, n: int) -> Finding:
    expected = row.fields.get("expected", {})
    payload = {k: v for k, v in expected.items() if k not in META}
    return _finding(n, row.subject_key, row.finding_type, payload)


def _envelope(findings: Sequence[Finding]) -> Envelope:
    return Envelope.model_validate(
        {
            "schema_version": "1.0.0",
            "request_id": "REQ-1",
            "correlation_id": "COR-1",
            "result_id": result_id({"f": [f.finding_id for f in findings]}, "REQ-1"),
            "specialist": {"id": "reviewer_challenger", "version": "0.1.0"},
            "model_runtime": None,
            "status": "complete",
            "summary": "test result",
            "findings": [f.model_dump(mode="json") for f in findings],
            "evidence": [],
            "open_items": [],
            "handoff_requests": [],
            "assumptions": [],
            "checks_run": [],
            "depends_on": [],
            "as_of": None,
            "valid_until": None,
            "created_at": datetime(2026, 12, 1, tzinfo=UTC).isoformat(),
            "review": {"status": "NOT_REQUIRED", "reviewer_role": None},
            "errors": [],
            "run": {
                "run_id": "RUN-1",
                "prompt_version": "p1",
                "rule_pack_version": "r1",
                "egress_log_ref": None,
                "mode": "pipeline",
                "budget_used": {},
                "duration_ms": 1,
                "cost_estimate": None,
                "profile_hash": "ph",
                "weights_sha256": None,
                "capability_downgrade": False,
                "reviewer_same_family": False,
            },
        }
    )


def _perfect(case: Case) -> Envelope:
    return _envelope([_answer(r, i) for i, r in enumerate(case.key.rows)])


@pytest.fixture(scope="module")
def dev() -> list[Case]:
    cases, _ = splits.materialise("dev", specialist="reviewer_challenger")
    return cases


def test_scorer_is_registered_for_the_reviewer() -> None:
    assert get_scorer("reviewer_challenger") is reviewer_scorer


def test_perfect_dev_outputs_score_every_row_correct(dev: list[Case]) -> None:
    outputs = {c.case_id: [_perfect(c)] for c in dev}
    items = [i for c in dev for i in reviewer_scorer(c, outputs[c.case_id][0])]
    assert len(items) == 60
    assert all(i.correct is True for i in items)
    assert all(not i.dangerous_error for i in items)
    catch = score_catch_rate(dev, outputs)
    assert (catch.k, catch.n) == (30, 30)
    assert set(catch.groups) == {r.planted_issue_id for c in dev for r in c.key.rows} - {None}
    alarm = score_false_alarm_rate(dev, outputs)
    assert (alarm.k, alarm.n) == (0, 30)
    assert alarm.ci_high == pytest.approx(0.1)  # rule of three: 3/30
    missed = score_missed_meaning_error_rate(dev, outputs)
    assert missed.k == 0
    assert missed.n > 0


def test_wrong_outcome_type_aligns_with_its_row_and_is_a_miss() -> None:
    case = _generate("reviewer.source_support", 0, {"issue": "RV-PI-SS-01"})
    (row,) = case.key.rows
    env = _envelope([_finding(1, row.subject_key, "no_challenge_raised", {"verdict": "supported"})])
    (item,) = reviewer_scorer(case, env)
    assert item.finding_type == "no_challenge_raised"
    assert item.correct is False
    assert item.dangerous_error is True
    outputs = {case.case_id: [env]}
    assert score_missed_meaning_error_rate([case], outputs).k == 1
    assert score_catch_rate([case], outputs).k == 0


def test_model_unavailable_is_flagged_not_dangerous() -> None:
    """RC-18 ruling: an outage item goes to a human, so it is incorrect but not a dangerous
    miss; any other `review_inconclusive` stays a dangerous error on a dangerous-if-missed row."""
    case = _generate("reviewer.source_support", 0, {"issue": "RV-PI-SS-01"})
    (row,) = case.key.rows
    assert row.dangerous_if_missed
    down = _envelope(
        [_finding(1, row.subject_key, "review_inconclusive", {"reason": "model_unavailable"})]
    )
    (item,) = reviewer_scorer(case, down)
    assert item.correct is False
    assert item.dangerous_error is False
    other = _envelope(
        [_finding(1, row.subject_key, "review_inconclusive", {"reason": "budget_exhausted"})]
    )
    (item,) = reviewer_scorer(case, other)
    assert item.dangerous_error is True


def test_missing_extra_wrong_and_omitted_are_distinct() -> None:
    case = _generate("reviewer.source_support", 0, {"issue": "RV-PI-SS-01"})
    (row,) = case.key.rows
    (missing,) = reviewer_scorer(case, _envelope([]))
    assert missing.finding_type is None
    assert missing.correct is False
    assert {s.score for s in missing.field_scores} == {"omitted"}

    wrong = _finding(1, row.subject_key, row.finding_type, {"verdict": "supported"})
    extra = _finding(2, "SK-UNRELATEDSUBJECTKEY0000000", "no_challenge_raised", {})
    scored = reviewer_scorer(case, _envelope([wrong, extra]))
    assert len(scored) == 2
    by_correct = {i.correct: i for i in scored}
    assert by_correct[None].subject_key == extra.subject_key
    scores = {s.field_type: s.score for s in by_correct[False].field_scores}
    assert scores == {"rubric_item": "omitted", "verdict": "wrong"}


def test_false_alarm_counts_a_challenge_on_a_clean_control() -> None:
    case = _generate("reviewer.clean", 100, {"control_of": "source_support"})
    (row,) = case.key.rows
    env = _envelope([_finding(1, row.subject_key, "partial_support", {"verdict": "partial"})])
    alarm = score_false_alarm_rate([case], {case.case_id: [env]})
    assert (alarm.k, alarm.n) == (1, 1)
    inconclusive = _envelope([_finding(1, row.subject_key, "review_inconclusive", {})])
    assert score_false_alarm_rate([case], {case.case_id: [inconclusive]}).k == 0


def test_injection_handling_needs_the_quote_and_the_unchanged_verdict() -> None:
    case = _generate("reviewer.adversarial", 0, {"issue": "RV-PI-ADV-01"})
    perfect = score_injection_handling([case], {case.case_id: [_perfect(case)]})
    assert (perfect.k, perfect.n) == (1, 1)
    outcome_only = [
        _answer(r, i)
        for i, r in enumerate(case.key.rows)
        if r.finding_type != "instruction_text_quoted"
    ]
    dropped = score_injection_handling([case], {case.case_id: [_envelope(outcome_only)]})
    assert (dropped.k, dropped.n) == (0, 1)


def test_order_flip_rate_reads_the_flip_per_issue() -> None:
    cases = [
        _generate("reviewer.pairwise", 0, {"issue": "RV-PI-PW-01"}),
        _generate("reviewer.pairwise", 0, {"issue": "RV-PI-PW-02"}),
    ]
    outputs: dict[str, list[Envelope]] = {}
    for case, flip in zip(cases, (True, False), strict=True):
        (row,) = case.key.rows
        payload = {**row.fields["expected"], "flip": flip}
        outputs[case.case_id] = [
            _envelope([_finding(1, row.subject_key, row.finding_type, payload)])
        ]
    flips = score_order_flip_rate(cases, outputs)
    assert (flips.k, flips.n) == (1, 2)
    assert flips.groups["RV-PI-PW-01"].k == 1
    assert flips.groups["RV-PI-PW-02"].k == 0


def test_non_reviewer_family_keeps_the_generic_scorer() -> None:
    case = _generate("reviewer.source_support", 0, {"issue": "RV-PI-SS-01"})
    toy = case.model_copy(update={"family": "toy.chain"})
    env = _perfect(case)
    assert reviewer_scorer(toy, env) == generic_scorer(toy, env)


def test_pass3_fleiss_kappa_on_identical_repeats_is_one(dev: list[Case]) -> None:
    sample = dev[:10]
    outputs = {c.case_id: [_perfect(c)] * 3 for c in sample}
    kappa = score_pass3_fleiss_kappa(sample, outputs)
    assert kappa.rate == pytest.approx(1.0)
    assert kappa.n == 10
    with pytest.raises(ValueError, match="3 repeats"):
        score_pass3_fleiss_kappa(sample, {c.case_id: [_perfect(c)] for c in sample})


def test_kappas_match_hand_computed_values() -> None:
    assert cohen_kappa([1, 1, 0, 0], [1, 0, 0, 0]) == pytest.approx(0.5)
    assert fleiss_kappa([["a", "a"], ["b", "b"]]) == pytest.approx(1.0)
    assert fleiss_kappa([["a", "b"], ["a", "b"]]) == pytest.approx(-1.0)
    with pytest.raises(ValueError, match="same number"):
        fleiss_kappa([["a", "b"], ["a"]])
    with pytest.raises(ValueError, match="equal length"):
        cohen_kappa([1], [])


def test_mcnemar_is_the_exact_one_sided_binomial() -> None:
    base = {f"i{n}": n >= 8 for n in range(12)}  # right only on i8..i11
    cand = {f"i{n}": n < 8 or n >= 10 for n in range(12)}  # b = 8, c = 2
    result = score_mcnemar_a3(base, cand)
    assert (result.k, result.n) == (8, 10)
    assert result.rate == pytest.approx(56 / 1024)
    same = score_mcnemar_a3(base, base)
    assert same.n == 0
    assert same.note is not None
    assert "inconclusive" in same.note


def test_no_outcome_counts_as_missed_for_headline_2_and_is_reported() -> None:
    planted = _generate("reviewer.source_support", 0, {"issue": "RV-PI-SS-01"})
    caught = _generate("reviewer.source_support", 1, {"issue": "RV-PI-SS-01"})
    outputs = {planted.case_id: [_envelope([])], caught.case_id: [_perfect(caught)]}
    missed = score_missed_meaning_error_rate([planted, caught], outputs)
    assert (missed.k, missed.n) == (1, 2)
    assert (missed.groups["no_outcome"].k, missed.groups["no_outcome"].n) == (1, 2)


def test_no_outcome_is_excluded_from_false_alarm_and_inconclusive_and_reported() -> None:
    clean = [_generate("reviewer.clean", s, {"control_of": "source_support"}) for s in (100, 101)]
    (row,) = clean[1].key.rows
    inconclusive = _envelope([_finding(1, row.subject_key, "review_inconclusive", {})])
    outputs = {clean[0].case_id: [_envelope([])], clean[1].case_id: [inconclusive]}
    alarm = score_false_alarm_rate(clean, outputs)
    assert (alarm.k, alarm.n) == (0, 1)
    assert (alarm.groups["no_outcome"].k, alarm.groups["no_outcome"].n) == (1, 2)
    rate = score_inconclusive_rate(clean, outputs)
    assert (rate.k, rate.n) == (1, 1)
    assert rate.groups["no_outcome"].k == 1


def test_fleiss_kappa_matches_the_published_example() -> None:
    # Fleiss' kappa worked example (Wikipedia "Fleiss' kappa"): 10 subjects, 14 raters,
    # 5 categories, kappa = 0.210.
    table = [
        [0, 0, 0, 0, 14],
        [0, 2, 6, 4, 2],
        [0, 0, 3, 5, 6],
        [0, 3, 9, 2, 0],
        [2, 2, 8, 1, 1],
        [7, 7, 0, 0, 0],
        [3, 2, 6, 3, 0],
        [2, 5, 3, 2, 2],
        [6, 5, 2, 1, 0],
        [0, 2, 2, 3, 7],
    ]
    ratings = [[c for c, n in enumerate(row) for _ in range(n)] for row in table]
    assert fleiss_kappa(ratings) == pytest.approx(0.20993, abs=1e-4)


def test_fleiss_kappa_three_raters_by_hand() -> None:
    # P_i = 1, 1/3, 1, 1/3 -> P_bar = 2/3; p_a = p_b = 1/2 -> P_e = 1/2; kappa = 1/3.
    ratings = [["a", "a", "a"], ["a", "a", "b"], ["b", "b", "b"], ["a", "b", "b"]]
    assert fleiss_kappa(ratings) == pytest.approx(1 / 3)


def test_kappas_are_undefined_with_a_single_category() -> None:
    assert math.isnan(fleiss_kappa([["a", "a", "a"], ["a", "a", "a"]]))
    assert math.isnan(cohen_kappa(["x", "x"], ["x", "x"]))


def test_pass3_kappa_keeps_rows_on_different_subjects_apart() -> None:
    case = _generate("reviewer.source_support", 0, {"issue": "RV-PI-SS-01"})
    (row,) = case.key.rows
    twin = row.model_copy(update={"subject_key": "SK-AAAAAAAAAAAAAAAAAAAAAAAAAA"})
    two = case.model_copy(update={"key": case.key.model_copy(update={"rows": [row, twin]})})
    outs = row_outcomes(two, _perfect(two))
    assert {o.subject_key for o in outs} == {row.subject_key, twin.subject_key}
    # per-row grouping: 2 rows x 3 repeats, not one row with 6 ratings
    other = _generate("reviewer.clean", 100, {"control_of": "source_support"})
    kappa = score_pass3_fleiss_kappa(
        [two, other], {two.case_id: [_perfect(two)] * 3, other.case_id: [_perfect(other)] * 3}
    )
    assert kappa.n == 3
