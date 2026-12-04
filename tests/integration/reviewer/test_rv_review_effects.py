"""The review effects the coordinator applies (DOC3-RC §P.3.6; A10 10d): RC-5 pause, RC-4
summary strike, RC-6 rounds and escalation, RC-15 read-time cap, the rerun and human paths that
settle a link (`finding.recomputed`), the per-node "effects applied" memory, the run's rule pack
(`ctx.rulepack`, `spot_check.min_one_large`) and `reviewer.enabled=false` (A2)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, ClassVar

import pytest

from amber.core.agent.pipeline import CoreOutcome
from amber.core.contract.decisions import HumanDecision
from amber.core.contract.envelope import Envelope
from amber.core.contract.finding import Confidence, Finding
from amber.core.contract.ids import finding_id, subject_key
from amber.core.contract.registries import DecisionKind
from amber.core.coordinator import Coordinator
from amber.core.coordinator.reviewer_trigger import LinkRow, is_flag_verdict
from amber.core.specialist import RunContext
from amber.core.store import output_hash
from amber.core.wiring import RulePackView
from tests.integration.coordinator import harness
from tests.integration.coordinator.harness import ToyWiring, coordinator, profile, toy
from tests.integration.reviewer.rv_model_harness import rulepack
from tests.integration.reviewer.test_rv_trigger_coordinator import FakeReviewer, run_sc

SC = "spec_submittal_compliance"


class ScriptedReviewer(FakeReviewer):
    """Flags every target with the scripted (type, severity, payload)."""

    script: ClassVar[list[tuple[str, str, dict[str, Any]]]] = []

    def assemble(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> Envelope:
        env = super().assemble(tool, outcome, ctx)
        targets = [str(t) for t in ctx.request.task["target_finding_ids"]]
        out: list[Finding] = []
        for type_, severity, payload in type(self).script:
            subject = {"targets": targets, "type": type_}
            out.append(
                Finding(
                    finding_id=finding_id(type_, subject, []),
                    subject_key=subject_key("review_target", subject),
                    type=type_,
                    statement=f"{type_} (scripted).",
                    severity=severity,  # type: ignore[arg-type]
                    values=[],
                    payload=payload,
                    confidence=Confidence(
                        band="low", kind="judgment", calibration="uncalibrated", method="fake"
                    ),
                    evidence_ids=[],
                    target_finding_ids=targets,
                )
            )
        return env.model_copy(update={"findings": [*env.findings, *out]})


def _scripted(*script: tuple[str, str, dict[str, Any]]) -> type[ScriptedReviewer]:
    ScriptedReviewer.tasks = []
    ScriptedReviewer.script = list(script)
    return ScriptedReviewer


class LinkStore:
    """In-memory `ReviewEffectsStore` with stored links (`rows`: target -> LinkRows)."""

    def __init__(self, rows: dict[str, list[LinkRow]] | None = None, *, fail: int = 0) -> None:
        self.rows = rows or {}
        self.dispute: dict[str, str] = {}
        self.fail = fail

    def _find(self, rid: str, target: str) -> LinkRow | None:
        return next((r for r in self.rows.get(target, []) if r.review_finding_id == rid), None)

    async def set_dispute_state(self, finding_id: str, state: Any) -> None:
        self.dispute[finding_id] = state

    def open_links(self, target_finding_id: str) -> list[tuple[str, int]]:
        """Open flag links only, like `ReviewLinkRepo` (a `supported` link is no flag)."""
        rows = self.rows.get(target_finding_id, [])
        return [
            (r.review_finding_id, r.round_no)
            for r in rows
            if r.state == "open" and is_flag_verdict(r.verdict)
        ]

    def link_state(self, review_finding_id: str, target_finding_id: str) -> Any:
        row = self._find(review_finding_id, target_finding_id)
        return None if row is None else row.state

    async def set_link_state(
        self, review_finding_id: str, target_finding_id: str, state: Any
    ) -> bool:
        row = self._find(review_finding_id, target_finding_id)
        if row is None or row.state != "open":
            return False
        rows = self.rows[target_finding_id]
        rows[rows.index(row)] = replace(row, state=state)
        return True

    async def dispute_if_open(self, review_finding_id: str, target_finding_id: str) -> bool:
        if self.fail:
            self.fail -= 1
            raise RuntimeError("store write failed")
        if self.link_state(review_finding_id, target_finding_id) not in (None, "open"):
            return False
        self.dispute[target_finding_id] = "disputed"
        return True

    def links(self, target_finding_id: str) -> list[LinkRow]:
        return list(self.rows.get(target_finding_id, []))

    async def settle_link(self, review_finding_id: str, target_finding_id: str, state: Any) -> bool:
        if not await self.set_link_state(review_finding_id, target_finding_id, state):
            return False
        if not self.open_links(target_finding_id):
            await self.set_dispute_state(target_finding_id, "resolved")
        return True


def _coord(
    reviewer: type[FakeReviewer], store: LinkStore, *, wiring: ToyWiring | None = None
) -> tuple[Coordinator, Any]:
    return coordinator(toy(SC), reviewer, review_store=lambda _s: store, wiring=wiring)


def _target(env: Envelope) -> str:
    (fid,) = [f.finding_id for f in env.findings if f.type == "toy_value"]
    return fid


def _earlier(target: str, *, round_no: int = 1, state: Any = "open") -> dict[str, list[LinkRow]]:
    return {target: [LinkRow("RF-OLD", round_no, state, "COR-EARLIER", "sha256:old")]}


def _target_id() -> str:
    """The toy compliance finding id (stable across runs)."""
    reviewer = _scripted()
    coord, _ = _coord(reviewer, LinkStore())
    return _target(run_sc(coord, size="large"))


def test_a_blocking_flag_pauses_the_item() -> None:
    """RC-5: a blocking reviewer flag pauses its target (a check row per paused item)."""
    coord, _ = _coord(_scripted(("source_mismatch", "blocking", {})), LinkStore())
    env = run_sc(coord, size="large")
    target = _target(env)
    rc5 = [c for c in env.checks_run if c.check_id == "RC-5"]
    assert [(c.location, c.result) for c in rc5] == [(target, "fail")]


def test_an_uncited_equivalence_is_struck_from_the_summary() -> None:
    """RC-4: the package summary says the equivalence wording of the target is struck."""
    reviewer = _scripted(("equivalence_unsupported", "review", {"cause": "one_side_uncited"}))
    coord, _ = _coord(reviewer, LinkStore())
    env = run_sc(coord, size="large")
    assert f"equivalence wording struck for {_target(env)}" in env.summary
    assert any(c.check_id == "RC-4" and c.location == _target(env) for c in env.checks_run)


def test_an_open_link_caps_readiness_at_check() -> None:
    """RC-15: a target with an open review link is capped at Check (read time, a check row);
    the finding itself is unchanged. The link was written earlier by this same request (round
    1), and this review raises no flag, so the link stays open."""
    coord, _ = _coord(_scripted(), LinkStore())
    first = run_sc(coord, size="large")
    target = _target(first)
    rows = {target: [LinkRow("RF-OLD", 1, "open", first.correlation_id, "sha256:old")]}
    coord, _ = _coord(_scripted(("spot_check_selected", "info", {})), LinkStore(rows))
    env = run_sc(coord, size="large")
    (rc15,) = [c for c in env.checks_run if c.check_id == "RC-15"]
    assert rc15.location == target
    (f,) = [f for f in env.findings if f.finding_id == target]
    assert f.confidence.band == "high"


def test_an_open_no_challenge_link_does_not_cap_readiness() -> None:
    """RC-15 caps only on an open flag: a round-1 `supported` link stays open, no RC-15 row."""
    coord, _ = _coord(_scripted(), LinkStore())
    first = run_sc(coord, size="large")
    target = _target(first)
    rows = {
        target: [
            LinkRow("RF-OK", 1, "open", first.correlation_id, "sha256:old", verdict="supported")
        ]
    }
    coord, _ = _coord(_scripted(("spot_check_selected", "info", {})), LinkStore(rows))
    env = run_sc(coord, size="large")
    assert [c for c in env.checks_run if c.check_id == "RC-15"] == []


def test_round_two_flag_after_a_no_challenge_round_does_not_escalate() -> None:
    """RC-6: round 2 is counted (a `supported` round-1 link is a round), but the flag is not
    escalated: the target was not flagged in round 1."""
    target = _target_id()
    reviewer = _scripted(("source_mismatch", "review", {}))
    earlier = {
        target: [LinkRow("RF-OLD", 1, "open", "COR-EARLIER", "sha256:old", verdict="supported")]
    }
    coord, _ = _coord(reviewer, LinkStore(earlier))
    env = run_sc(coord, size="large")
    (task,) = reviewer.tasks
    assert (task["round_no"], task["parent_correlation_id"]) == (2, "COR-EARLIER")
    escalated = [
        o
        for o in env.open_items
        if o.from_role == "coordinator" and o.reason_code == "REVIEW_CHALLENGE"
    ]
    assert escalated == []


def test_round_info_comes_from_earlier_links() -> None:
    """RC-6: an earlier request's round-1 link makes this review round 2, with its parent."""
    target = _target_id()
    reviewer = _scripted()
    coord, _ = _coord(reviewer, LinkStore(_earlier(target)))
    run_sc(coord, size="large")
    (task,) = reviewer.tasks
    assert (task["round_no"], task["parent_correlation_id"]) == (2, "COR-EARLIER")


def test_round_two_flag_escalates_with_an_open_item() -> None:
    """RC-6: flagged again in round 2 -> a blocking REVIEW_CHALLENGE for procurement_manager."""
    target = _target_id()
    coord, _ = _coord(_scripted(("source_mismatch", "review", {})), LinkStore(_earlier(target)))
    env = run_sc(coord, size="large")
    items = [o for o in env.open_items if o.from_role == "coordinator"]
    (item,) = [o for o in items if o.reason_code == "REVIEW_CHALLENGE"]
    assert item.finding_ids == [target]
    assert item.owner_role == "procurement_manager"
    assert item.blocking
    assert env.status == "needs_human"


def test_no_third_round() -> None:
    """RC-6: a target that already had round 2 is not reviewed again."""
    target = _target_id()
    reviewer = _scripted()
    coord, _ = _coord(reviewer, LinkStore(_earlier(target, round_no=2)))
    env = run_sc(coord, size="large")
    assert reviewer.tasks == []
    assert any(c.check_id == "RC-6" and c.location == target for c in env.checks_run)


def test_a_clearing_rerun_settles_the_link_and_recomputes_the_target() -> None:
    """Round 2 raises no challenge: the earlier link is cleared_by_rerun, the dispute resolved
    and `finding.recomputed` is emitted for the target."""
    target = _target_id()
    earlier = {
        target: [
            LinkRow("RF-OLD", 1, "open", "COR-EARLIER", "sha256:old", check_kind="source_support")
        ]
    }
    store = LinkStore(earlier)
    clear = ("no_challenge_raised", "info", {"check_kind": "source_support"})
    coord, log = _coord(_scripted(clear), store)
    env = run_sc(coord, size="large")
    assert store.link_state("RF-OLD", target) == "cleared_by_rerun"
    assert store.dispute[target] == "resolved"
    events = [e for e in log.list(env.run.run_id) if e.kind == "finding.recomputed"]
    assert [e.payload["finding_id"] for e in events] == [target]
    assert events[0].payload["output_hash_before"] == "sha256:old"


def test_a_clearing_rerun_clears_only_its_own_check_kind() -> None:
    """N-a: round 2 raises no challenge on source_support and is inconclusive on equivalence.
    Only the source_support link is cleared; the round-1 equivalence flag stays open, so the
    dispute is not resolved."""
    target = _target_id()
    earlier = {
        target: [
            LinkRow("RF-SS", 1, "open", "COR-EARLIER", "sha256:old", check_kind="source_support"),
            LinkRow("RF-EQ", 1, "open", "COR-EARLIER", "sha256:old", check_kind="equivalence"),
        ]
    }
    store = LinkStore(earlier)
    reviewer = _scripted(
        ("no_challenge_raised", "info", {"check_kind": "source_support"}),
        ("review_inconclusive", "info", {"check_kind": "equivalence"}),
    )
    coord, _ = _coord(reviewer, store)
    run_sc(coord, size="large")
    assert store.link_state("RF-SS", target) == "cleared_by_rerun"
    assert store.link_state("RF-EQ", target) == "open"
    assert store.dispute.get(target) != "resolved"


def test_an_inconclusive_round_two_does_not_clear_the_challenge() -> None:
    """B2: only a released `no_challenge_raised` clears a target by rerun. A round-2 review that
    released `review_inconclusive` (e.g. budget cut) leaves the round-1 challenge open and the
    dispute as it was; nothing is recomputed."""
    target = _target_id()
    store = LinkStore(_earlier(target))
    coord, log = _coord(_scripted(("review_inconclusive", "info", {})), store)
    env = run_sc(coord, size="large")
    assert store.link_state("RF-OLD", target) == "open"
    assert target not in store.dispute
    assert [e for e in log.list(env.run.run_id) if e.kind == "finding.recomputed"] == []


def _decision(target: str, *, by: str = "human:pm", subject: str | None = None) -> HumanDecision:
    return HumanDecision(
        decision_id="HD-1",
        kind=DecisionKind.DISPUTE_RESOLUTION,
        subject_ref=subject or f"RF-OLD#{target}",
        subject_hash="sha256:old",
        decided_by=by,
        decided_at=datetime(2026, 12, 4, tzinfo=UTC),
        decision={},
        reasons=["checked against the evidence"],
    )


def _resolve(coord: Coordinator, decision: HumanDecision) -> bool:
    return asyncio.run(coord.resolve_review_challenge(decision, scope_ids=frozenset({"S-1"})))


def test_answering_the_challenge_resolves_the_link() -> None:
    """A human dispute_resolution on the link: resolved_by_human, dispute resolved,
    `decision.recorded` and `finding.recomputed` (unchanged output: early cutoff)."""
    target = _target_id()
    store = LinkStore(_earlier(target))
    coord, log = _coord(_scripted(), store)
    assert _resolve(coord, _decision(target)) is True
    assert store.link_state("RF-OLD", target) == "resolved_by_human"
    assert store.dispute[target] == "resolved"
    assert [e.kind for e in log.list("RUN-CONTROLS")] == ["decision.recorded", "finding.recomputed"]
    assert _resolve(coord, _decision(target)) is False  # the link already left open


def test_an_agent_cannot_resolve_a_challenge() -> None:
    target = _target_id()
    store = LinkStore(_earlier(target))
    coord, _ = _coord(_scripted(), store)
    with pytest.raises(PermissionError):
        _resolve(coord, _decision(target, by="agent:reviewer_challenger"))
    assert store.link_state("RF-OLD", target) == "open"


def test_a_decision_about_another_link_is_refused() -> None:
    target = _target_id()
    store = LinkStore(_earlier(target))
    coord, _ = _coord(_scripted(), store)
    for subject in ("RF-OTHER#" + target, target):
        with pytest.raises(ValueError, match="review link"):
            _resolve(coord, _decision(target, subject=subject))
    assert store.link_state("RF-OLD", target) == "open"


def test_a_failed_effect_write_is_reapplied_on_replay() -> None:
    """The first call's write fails; a re-call replays the node and applies its effects."""
    reviewer = _scripted(("cross_specialist_inconsistency", "review", {}))
    store = LinkStore(fail=1)
    coord, _ = _coord(reviewer, store)
    first = run_sc(coord, size="large")
    assert any("store write failed" in e.message for e in first.errors)
    assert store.dispute == {}
    run_sc(coord, size="large")
    assert len(reviewer.tasks) == 1  # replayed, not re-run
    assert store.dispute == {_target(first): "disputed"}


def _pack(settings: dict[str, Any]) -> Callable[[str], RulePackView]:
    return lambda _folder: rulepack(settings)


def test_the_coordinator_reads_the_runs_rule_pack(monkeypatch: pytest.MonkeyPatch) -> None:
    """The trigger uses `ctx.rulepack` (the wiring's), not a disk load: the wiring's pack has
    rate 0 and `spot_check.min_one_large` false, so nothing is sampled."""
    monkeypatch.setattr(
        harness, "load_rulepack", _pack({"spot_check.rate": 0, "spot_check.min_one_large": False})
    )
    reviewer = _scripted()
    coord, _ = _coord(reviewer, LinkStore())
    run_sc(coord, size="large")
    assert reviewer.tasks == []


def test_reviewer_disabled_still_runs_the_code_checks() -> None:
    """A2: the triggered targets go to a person AND the reviewer still runs (its code-lane
    RC-13/RC-4/RC-8 checks; the reviewer reads the flag and plans no model unit)."""
    reviewer = _scripted()
    wiring = ToyWiring()
    wiring.profiles["cloud"] = profile().model_copy(update={"flags": {"reviewer.enabled": False}})
    coord, _ = _coord(reviewer, LinkStore(), wiring=wiring)
    env = run_sc(coord, size="large")
    assert len(reviewer.tasks) == 1
    items = [o for o in env.open_items if o.reason_code == "REVIEW_CHALLENGE"]
    assert [o.finding_ids for o in items] == [[_target(env)]]


def test_a_recall_keeps_the_review_notes_without_writing_again() -> None:
    """B1: the replayed review node still yields its RC-5 rows and RC-6 escalation in the
    re-call's package; the store is not written twice."""
    target = _target_id()
    store = LinkStore(_earlier(target))
    coord, _ = _coord(_scripted(("source_mismatch", "blocking", {})), store)
    first = run_sc(coord, size="large")
    writes = dict(store.dispute)
    second = run_sc(coord, size="large")
    for env in (first, second):
        assert [c.location for c in env.checks_run if c.check_id == "RC-5"] == [target]
        assert any(o.reason_code == "REVIEW_CHALLENGE" and o.blocking for o in env.open_items)
        assert env.status == "needs_human"
    assert store.dispute == writes


def test_rc15_rows_are_one_per_target() -> None:
    """S6: two reviewer nodes on one target still give one RC-15 row (derived at assembly)."""
    coord, _ = _coord(_scripted(), LinkStore())
    first = run_sc(coord, size="large")
    target = _target(first)
    rows = {
        target: [
            LinkRow("RF-A", 1, "open", first.correlation_id, "h"),
            LinkRow("RF-B", 1, "open", first.correlation_id, "h"),
        ]
    }
    coord, _ = _coord(_scripted(("spot_check_selected", "info", {})), LinkStore(rows))
    env = run_sc(coord, size="large")
    assert [c.location for c in env.checks_run if c.check_id == "RC-15"] == [target]


def test_an_unchanged_rerun_is_the_same_round_and_does_not_escalate() -> None:
    """S3: the earlier round-1 link has the target's current output_hash (the producer re-ran
    with no change): the review is round 1 again and a flag does not escalate."""
    reviewer = _scripted()
    coord, _ = _coord(reviewer, LinkStore())
    first = run_sc(coord, size="large")
    (f,) = [f for f in first.findings if f.type == "toy_value"]
    rows = {f.finding_id: [LinkRow("RF-OLD", 1, "open", "COR-EARLIER", output_hash(f))]}
    reviewer = _scripted(("source_mismatch", "review", {}))
    coord, _ = _coord(reviewer, LinkStore(rows))
    env = run_sc(coord, size="large")
    (task,) = reviewer.tasks
    assert task["round_no"] == 1
    assert not [o for o in env.open_items if o.from_role == "coordinator" and o.blocking]
