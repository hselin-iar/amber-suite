"""Coordinator side of the reviewer (DOC3-RC §P.3.6; A10 row 12): triggers per plan size,
task completion split by producer and 40 targets, the seeded TR-8 sample, review effects
written only through the coordinator's port, and the RC-15 read-time readiness cap."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import pytest

from amber.core.contract.envelope import Envelope
from amber.core.contract.finding import Confidence, Finding
from amber.core.contract.tasks.reviewer import ReviewFindingsTask
from amber.core.coordinator import sizing
from amber.core.coordinator.handoffs import LEAF_SPECIALISTS
from amber.core.coordinator.reviewer_trigger import (
    MAX_TARGETS,
    LinkRow,
    ProducedFinding,
    ProducerModel,
    RoundInfo,
    TriggerHit,
    apply_review_effects,
    clear_by_rerun,
    complete_review_task,
    consistency_task,
    evaluate_triggers,
    is_flag_verdict,
    pairwise_tasks,
    readiness_cap,
    readiness_caps,
    resolve_by_human,
    reviewer_enabled,
    round_for,
    sample_spot_checks,
)
from tests.integration.coordinator.harness import profile, request

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "reviewer"


def _f(
    fid: str,
    *,
    type_: str = "t",
    kind: Literal["extraction", "match", "judgment"] = "extraction",
    band: Literal["low", "medium", "high"] = "medium",
    severity: Literal["info", "review", "blocking"] = "info",
    method: str = "code",
    payload: dict[str, Any] | None = None,
    targets: list[str] | None = None,
) -> Finding:
    return Finding(
        finding_id=fid,
        subject_key="SK-" + fid,
        type=type_,
        statement="synthetic",
        severity=severity,
        confidence=Confidence(band=band, kind=kind, calibration="uncalibrated", method=method),
        evidence_ids=["E-1"],
        target_finding_ids=targets or [],
        payload=payload or {},
    )


def _p(specialist: str, f: Finding) -> ProducedFinding:
    return ProducedFinding(specialist, f, "R-1")


PRODUCED = [
    _p("compliance", _f("F-JUDGE", kind="judgment")),
    _p("prequal", _f("F-AGREE", method="gates+agreement=0.67")),
    _p("compliance", _f("F-BLOCK", severity="blocking")),
    _p(
        "bid_leveling", _f("F-TIE", type_="ordering_statement", payload={"too_close_to_call": True})
    ),
    _p("lead_time_prediction", _f("F-LT", type_="quote_optimistic")),
    _p(
        "schedule_delivery_risk",
        _f("F-SR", type_="procurement_chain", payload={"stages": [{"source_ref": "F-LT"}]}),
    ),
    _p("reviewer_challenger", _f("F-RV", kind="judgment", severity="blocking")),
    _p("compliance", _f("F-PLAIN")),
]


def test_small_plans_trigger_nothing() -> None:
    assert evaluate_triggers(PRODUCED, "small", profile()) == []


def test_medium_plans_trigger_only_cross_specialist_checks() -> None:
    hits = evaluate_triggers(PRODUCED, "medium", profile())
    assert [(h.code, h.finding_id, h.tool) for h in hits] == [
        ("TR-5", "F-LT", "reviewer.check_consistency")
    ]


def test_large_plans_fire_tr1_to_tr5_and_never_target_a_reviewer_finding() -> None:
    hits = evaluate_triggers(PRODUCED, "large", profile())
    got = {(h.code, h.finding_id) for h in hits}
    assert got == {
        ("TR-1", "F-JUDGE"),
        ("TR-2", "F-AGREE"),
        ("TR-3", "F-BLOCK"),
        ("TR-4", "F-TIE"),
        ("TR-5", "F-LT"),
    }
    assert all(h.finding_id != "F-RV" for h in hits)  # E2: the reviewer is a leaf
    assert next(h for h in hits if h.code == "TR-4").tool == "reviewer.challenge_pairwise"


def test_tr5_needs_the_lead_time_finding_consumed_by_schedule_risk() -> None:
    alone = [p for p in PRODUCED if p.specialist != "schedule_delivery_risk"]
    assert not any(h.code == "TR-5" for h in evaluate_triggers(alone, "large", profile()))


def test_spot_check_sample_is_seeded_and_at_least_one_on_large() -> None:
    pool = [_p("compliance", _f(f"F-{i:02d}", band="high")) for i in range(30)]
    a = sample_spot_checks(pool, Decimal("0.05"), "COR-1", large=True)
    assert a == sample_spot_checks(pool, Decimal("0.05"), "COR-1", large=True)
    assert len(a) == 2  # ceil(0.05 x 30)
    seeds = {
        tuple(sample_spot_checks(pool, Decimal("0.05"), f"COR-{i}", large=True)) for i in range(8)
    }
    assert len(seeds) > 1  # the seed picks the sample
    assert sample_spot_checks(pool[:3], Decimal("0.05"), "COR-1", large=True) != []
    assert sample_spot_checks(pool, Decimal("0.05"), "COR-1", large=False) == []
    low = [_p("compliance", _f("F-LOW", band="low"))]
    assert sample_spot_checks(low, Decimal("0.05"), "COR-1", large=True) == []


def test_completion_splits_by_producer_family_and_forty_targets() -> None:
    hits = [TriggerHit("TR-1", f"F-{i:03d}") for i in range(45)] + [TriggerHit("TR-3", "F-B")]
    producers = {f"F-{i:03d}": ProducerModel("alpha", "alpha-strong-1") for i in range(45)}
    producers["F-B"] = ProducerModel("beta", "beta-1")
    tasks = complete_review_task(
        {"trigger_codes": ["TR-6"]},
        hits,
        producers=producers,
        current_rubric="rc-rubric-0.3",
        round_info=RoundInfo(2, "COR-0"),
    )
    sizes = sorted(len(t["target_finding_ids"]) for t in tasks)
    assert sizes == [1, 5, MAX_TARGETS]
    for t in tasks:
        ReviewFindingsTask.model_validate(t)  # every split still validates (§P.2.6)
        assert t["trigger_codes"] == ["TR-1", "TR-3", "TR-6"]  # union, trigger order
        assert (t["rubric_version"], t["round_no"], t["parent_correlation_id"]) == (
            "rc-rubric-0.3",
            2,
            "COR-0",
        )
    beta = next(t for t in tasks if t["target_finding_ids"] == ["F-B"])
    assert (beta["producer_model_family"], beta["producer_model_id"]) == ("beta", "beta-1")


def test_completion_keeps_sender_values_and_unknown_producer_is_none() -> None:
    (task,) = complete_review_task(
        {"target_finding_ids": ["F-1"], "rubric_version": "rc-rubric-0.2"},
        [TriggerHit("TR-8", "F-2")],
        producers={},
        current_rubric="rc-rubric-0.3",
    )
    assert task["target_finding_ids"] == ["F-1", "F-2"]
    assert task["rubric_version"] == "rc-rubric-0.2"
    assert task["producer_model_family"] is None  # the reviewer labels it same_model (RC-10)


class FakeStore:
    def __init__(self, links: dict[str, list[tuple[str, int]]] | None = None) -> None:
        self.rounds = links or {}
        self.dispute: dict[str, str] = {}
        self.link_states: dict[tuple[str, str], str] = {}
        self.kinds: dict[str, str] = {}
        self.verdicts: dict[str, str] = {}

    async def set_dispute_state(self, finding_id: str, state: Any) -> None:
        self.dispute[finding_id] = state

    def open_links(self, target_finding_id: str) -> list[tuple[str, int]]:
        return [
            (r, n)
            for r, n in self.rounds.get(target_finding_id, [])
            if (r, target_finding_id) not in self.link_states
            and is_flag_verdict(self.verdicts.get(r, "not_supported"))
        ]

    def link_state(self, review_finding_id: str, target_finding_id: str) -> Any:
        key = (review_finding_id, target_finding_id)
        if key in self.link_states:
            return self.link_states[key]
        known = any(r == review_finding_id for r, _ in self.rounds.get(target_finding_id, []))
        return "open" if known else None

    async def set_link_state(
        self, review_finding_id: str, target_finding_id: str, state: Any
    ) -> bool:
        if self.link_state(review_finding_id, target_finding_id) != "open":
            return False
        self.link_states[(review_finding_id, target_finding_id)] = state
        return True

    async def dispute_if_open(self, review_finding_id: str, target_finding_id: str) -> bool:
        if self.link_state(review_finding_id, target_finding_id) not in (None, "open"):
            return False
        self.dispute[target_finding_id] = "disputed"
        return True

    def links(self, target_finding_id: str) -> list[LinkRow]:
        return [
            LinkRow(
                r,
                n,
                self.link_state(r, target_finding_id),
                f"COR-{n}",
                f"h-{r}",
                self.kinds.get(r, "source_support"),
                verdict=self.verdicts.get(r, "not_supported"),
            )
            for r, n in self.rounds.get(target_finding_id, [])
        ]

    async def settle_link(self, review_finding_id: str, target_finding_id: str, state: Any) -> bool:
        if not await self.set_link_state(review_finding_id, target_finding_id, state):
            return False
        if not self.open_links(target_finding_id):
            await self.set_dispute_state(target_finding_id, "resolved")
        return True


def _env(findings: list[Finding]) -> Envelope:
    env = Envelope.model_validate_json((FIXTURES / "check_consistency.envelope.json").read_text())
    return env.model_copy(update={"findings": findings})


@pytest.mark.asyncio
async def test_effects_dispute_pause_strike_and_supersede() -> None:
    store = FakeStore({"F-A": [("RF-OLD", 1)]})
    env = _env(
        [
            _f(
                "RF-1",
                type_="cross_specialist_inconsistency",
                targets=["F-A", "F-B"],
                severity="blocking",
            ),
            _f(
                "RF-2",
                type_="equivalence_unsupported",
                targets=["F-C"],
                severity="review",
                payload={"cause": "one_side_uncited"},
            ),
            _f("RF-3", type_="no_challenge_raised", targets=["F-D"]),
            _f("RF-4", type_="reviewer_disagreement", targets=["F-E"], severity="review"),
        ]
    )
    fx = await apply_review_effects(env, store, round_info=RoundInfo(2, "COR-1"))
    assert store.dispute == {"F-A": "disputed", "F-B": "disputed", "F-E": "disputed"}  # RC-21
    assert fx.paused_items == ["F-A", "F-B"]  # RC-5: blocking flags only
    assert fx.struck_equivalence == ["F-C"]  # RC-4
    assert store.link_states == {("RF-OLD", "F-A"): "superseded"}  # an earlier round's link


@pytest.mark.asyncio
async def test_round_two_flag_escalates_and_stops() -> None:
    """RC-6: flagged in round 1 and again in round 2 -> escalate to procurement_manager; no
    third round."""
    env = _env([_f("RF-9", type_="source_mismatch", targets=["F-A"], severity="blocking")])
    store = FakeStore({"F-A": [("RF-1", 1)]})
    fx = await apply_review_effects(env, store, round_info=RoundInfo(2, "COR-0"))
    assert fx.escalated == ["F-A"]
    assert fx.follow_up_allowed is False


@pytest.mark.asyncio
async def test_round_two_flag_after_a_round_one_no_challenge_does_not_escalate() -> None:
    """RC-6 needs the same target flagged in both rounds: a round-1 `supported` link (or no
    earlier link at all) is a round, not a flag. Still no third round."""
    env = _env([_f("RF-9", type_="source_mismatch", targets=["F-A"], severity="blocking")])
    store = FakeStore({"F-A": [("RF-1", 1)]})
    store.verdicts["RF-1"] = "supported"
    fx = await apply_review_effects(env, store, round_info=RoundInfo(2, "COR-0"))
    assert fx.escalated == []
    assert fx.follow_up_allowed is False
    fx = await apply_review_effects(env, FakeStore(), round_info=RoundInfo(2, "COR-0"))
    assert fx.escalated == []


def test_flag_rule() -> None:
    assert not is_flag_verdict("supported")
    assert all(is_flag_verdict(v) for v in ("not_supported", "partial", "cannot_assess", ""))


@pytest.mark.asyncio
async def test_link_resolution_paths() -> None:
    store = FakeStore({"F-A": [("RF-1", 1)], "F-B": [("RF-2", 1)]})
    assert await clear_by_rerun(store, "F-A", check_kinds={"source_support"}) == ["RF-1"]
    assert store.link_states[("RF-1", "F-A")] == "cleared_by_rerun"
    assert store.dispute["F-A"] == "resolved"
    await resolve_by_human(store, "F-B", review_finding_id="RF-2")
    assert store.link_states[("RF-2", "F-B")] == "resolved_by_human"
    assert store.dispute["F-B"] == "resolved"


def test_readiness_cap_is_read_time_only() -> None:
    """RC-15: an open link caps the band at Check; the finding itself is not changed."""
    f = _f("F-A", band="high")
    assert readiness_cap([f, _f("F-B")], ["F-A"]) == {"F-A": "Check"}
    assert f.confidence.band == "high"


def test_reviewer_enabled_flag_and_leaf_and_sizing() -> None:
    assert reviewer_enabled(profile())
    off = profile().model_copy(update={"flags": {"reviewer.enabled": False}})
    assert not reviewer_enabled(off)
    assert frozenset({"reviewer_challenger"}) == LEAF_SPECIALISTS
    many = request(task={"target_finding_ids": [f"F-{i}" for i in range(11)]})
    assert sizing.size(many, tool="reviewer.review_findings") == "large"
    four = request(task={"target_finding_ids": [f"F-{i}" for i in range(4)]})
    assert sizing.size(four, tool="reviewer.review_findings") == "medium"
    assert sizing.size(four, tool="reviewer.challenge_pairwise") == "small"
    assert sizing.size(four, tool="reviewer.check_consistency") == "small"


def test_spot_check_min_one_large_follows_the_rule_pack() -> None:
    """10d: `spot_check.min_one_large` false -> a tiny rate on a small pool samples nothing."""
    pool = [_p("compliance", _f(f"F-{i:02d}", band="high")) for i in range(3)]
    assert sample_spot_checks(pool, Decimal(0), "COR-1", large=True, min_one=True) != []
    assert sample_spot_checks(pool, Decimal(0), "COR-1", large=True, min_one=False) == []


def test_spot_check_pool_includes_earlier_no_challenge_targets() -> None:
    """10d (RC-8): an earlier `no_challenge_raised` target is in the TR-8 pool even when its
    band is not `high`."""
    low = [_p("compliance", _f("F-LOW", band="low"))]
    assert sample_spot_checks(low, Decimal(1), "COR-1", large=True) == []
    picked = sample_spot_checks(low, Decimal(1), "COR-1", large=True, already_reviewed=["F-LOW"])
    assert picked == ["F-LOW"]


def test_round_for_counts_earlier_requests_only_and_stops_at_rounds_max() -> None:
    """RC-6: round 2 after an earlier request's round 1 on a changed target; none past
    `rounds.max`."""
    store = FakeStore({"F-A": [("RF-1", 1)], "F-B": [("RF-1", 1), ("RF-2", 2)]})
    kw: dict[str, Any] = {"rounds_max": 2, "output_hash": "h-new"}
    assert round_for(store, "F-NEW", correlation_id="COR-9", **kw) == RoundInfo()
    assert round_for(store, "F-A", correlation_id="COR-9", **kw) == RoundInfo(2, "COR-1")
    # a re-call of the request that wrote round 1 is still round 1
    assert round_for(store, "F-A", correlation_id="COR-1", **kw) == RoundInfo()
    assert round_for(store, "F-B", correlation_id="COR-9", **kw) is None  # third run


def test_round_for_unchanged_rerun_is_the_same_round() -> None:
    """S3: a re-run that left the target's output_hash unchanged is the same round (no
    escalation); after round 2 an unchanged target is not reviewed again."""
    store = FakeStore({"F-A": [("RF-1", 1)], "F-B": [("RF-1", 1), ("RF-2", 2)]})
    assert (
        round_for(store, "F-A", correlation_id="COR-9", rounds_max=2, output_hash="h-RF-1")
        == RoundInfo()
    )
    assert (
        round_for(store, "F-B", correlation_id="COR-9", rounds_max=2, output_hash="h-RF-2") is None
    )


def test_round_for_keys_on_check_kind() -> None:
    store = FakeStore({"F-A": [("RF-1", 1)]})
    store.kinds["RF-1"] = "consistency"
    kw: dict[str, Any] = {"correlation_id": "COR-9", "rounds_max": 2, "output_hash": "h-new"}
    assert round_for(store, "F-A", check_kind="source_support", **kw) == RoundInfo()
    assert round_for(store, "F-A", check_kind="consistency", **kw) == RoundInfo(2, "COR-1")


@pytest.mark.asyncio
async def test_supersede_only_earlier_rounds_of_the_same_check_kind() -> None:
    """S2: a TR-5 (consistency) link and a TR-1 (source_support) link on one target in the same
    round leave each other open; only an earlier round's same-kind link is superseded."""
    store = FakeStore({"F-A": [("RF-SS", 1), ("RF-CC", 1), ("RF-OLD", 1)]})
    store.kinds.update({"RF-SS": "source_support", "RF-CC": "consistency"})
    store.kinds["RF-OLD"] = "consistency"
    env = _env([_f("RF-SS", type_="source_mismatch", targets=["F-A"], severity="review")])
    await apply_review_effects(env, store)  # round 1
    assert store.link_states == {}
    store.rounds["F-A"].append(("RF-SS2", 2))
    store.kinds["RF-SS2"] = "source_support"
    env2 = _env([_f("RF-SS2", type_="source_mismatch", targets=["F-A"], severity="review")])
    await apply_review_effects(env2, store, round_info=RoundInfo(2, "COR-1"))
    assert store.link_states == {("RF-SS", "F-A"): "superseded"}


def test_readiness_caps_reads_open_links_from_the_store() -> None:
    """RC-15 over the store: only targets with an open link are capped."""
    store = FakeStore({"F-A": [("RF-1", 1)], "F-B": [("RF-2", 1)]})
    store.link_states[("RF-2", "F-B")] = "resolved_by_human"
    fs = [_f("F-A", band="high"), _f("F-B", band="high"), _f("F-C")]
    assert readiness_caps(fs, store) == {"F-A": "Check"}


def test_tr4_tasks_one_per_driving_line() -> None:
    ids = ["F-L1", "F-R1", "F-L2", "F-R2", "F-X"]
    f = _f("F-ORD", type_="ordering_statement", payload={"driving_finding_ids": ids})
    tasks = pairwise_tasks(_p("bid_leveling", f))
    assert [(t["left_ref"], t["right_ref"]) for t in tasks] == [
        ({"finding_id": "F-L1"}, {"finding_id": "F-R1"}),
        ({"finding_id": "F-L2"}, {"finding_id": "F-R2"}),
    ]
    assert {t["comparison_finding_id"] for t in tasks} == {"F-ORD"}
    one = _f("F-ONE", type_="ordering_statement", payload={"driving_finding_ids": ["F-L"]})
    assert pairwise_tasks(_p("bid_leveling", one)) == []


def test_tr5_task_pairs_the_lead_time_finding_with_its_schedule_consumers() -> None:
    lt = _p("lead_time_prediction", _f("F-LT", type_="quote_conflict", payload={"item_id": "I-1"}))
    sr = _p("schedule_delivery_risk", _f("F-SR", payload={"stages": [{"source_ref": "F-LT"}]}))
    task = consistency_task(lt, [lt, sr])
    assert task == {
        "subject": {"kind": "item", "ref_id": "I-1"},
        "finding_ids": ["F-LT", "F-SR"],
        "trigger_codes": ["TR-5"],
    }
    assert consistency_task(lt, [lt]) is None
