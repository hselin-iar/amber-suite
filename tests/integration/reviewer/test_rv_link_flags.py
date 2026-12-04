"""The coordinator over links the reviewer itself wrote (RC-14 sub-PR): a real SQLite store, the
real `ReviewerSpecialist` writing `ReviewLink` rows through `ctx.store`, and the coordinator's
`ReviewLinkRepo` reading them. A link is a flag unless its verdict is `supported`: an open
no-challenge link does not cap readiness (RC-15), does not keep a dispute from settling, and a
round-1 no-challenge review followed by a round-2 flag does not escalate (RC-6), while a round-1
flag followed by a round-2 flag does. An RC-19 disagreement is a flag even when the reviewer's
own verdict was `supported`; an inconclusive outcome and an item whose checker call failed write
no link."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import select

from amber.core.contract.envelope import Envelope
from amber.core.coordinator.reviewer_trigger import (
    RoundInfo,
    apply_review_effects,
    earlier_flags,
    readiness_caps,
    resolve_by_human,
)
from amber.core.llm import LLMGateway, ReplayTransport
from amber.core.store import ResultRepo, ScopeGuard, open_store, sqlite_url
from amber.core.store import schema as t
from amber.core.store.repos.review_links import ReviewLinkRepo
from amber.specialists.reviewer.config import ReviewerConfig
from tests.fakes.checker import FakeChecker
from tests.integration.reviewer.rv_model_harness import (
    FIXTURES,
    SCOPE_A,
    CheckerRouter,
    gateway_over,
    replay_gateway,
    run_model_tool,
)
from tests.integration.reviewer.rv_replays import (
    EV_LEAD,
    SCENARIOS,
    T1,
    lead_time_target,
    lead_time_with_values,
)
from tests.integration.reviewer.test_rv_cache import ACCESS, Bench
from tests.integration.toy.toy import NoStore
from tests.unit.llm.fake_openai import FakeOpenAIServer
from tests.unit.store.conftest import make_envelope


@pytest_asyncio.fixture
async def bench(tmp_path: Path, request: pytest.FixtureRequest) -> AsyncIterator[Bench]:
    """`indirect` param: the target store factory (default `lead_time_target`)."""
    store = await open_store(sqlite_url(tmp_path / "rv_links.db"))
    findings = getattr(request, "param", lead_time_target)()
    # the target as the producer's result stored it (dispute_state is written on this row)
    guard = ScopeGuard.for_run(findings.scopes, ACCESS)
    await ResultRepo(store).save(guard, SCOPE_A, make_envelope([findings.get(T1)], [EV_LEAD]))
    try:
        yield Bench(store, findings)
    finally:
        await store.stop()
        store.close()


async def _review(
    bench: Bench,
    scenario: str,
    *,
    store: Any = None,
    llm: LLMGateway | None = None,
    settings: dict[str, Any] | None = None,
) -> Envelope:
    """One reviewer run of a recorded scenario; it writes its links into the bench store
    unless another `store` is given."""
    s = SCENARIOS[scenario]
    gateway, replay = replay_gateway(scenario, "cloud")
    run = await run_model_tool(
        bench.findings,
        s.task,
        tool=s.tool,
        mode=s.mode,
        llm=llm or gateway,
        settings={**(s.settings or {}), **(settings or {})} or None,
        store=bench.handle() if store is None else store,
    )
    if llm is None:
        assert replay.remaining == 0
    return run.envelope


def _repo(bench: Bench) -> ReviewLinkRepo:
    return ReviewLinkRepo(bench.store, ScopeGuard.for_run(bench.findings.scopes, ACCESS))


def _dispute(bench: Bench) -> str:
    with bench.store.read() as conn:
        q = select(t.finding.c.dispute_state).where(t.finding.c.finding_id == T1)
        return str(conn.execute(q).scalar_one())


@pytest.mark.asyncio
async def test_open_no_challenge_link_does_not_cap_readiness(bench: Bench) -> None:
    env = await _review(bench, "rf_pipeline_supported")
    assert [f.type for f in env.findings] == ["no_challenge_raised"]
    repo = _repo(bench)
    assert [(r.verdict, r.state) for r in repo.links(T1)] == [("supported", "open")]
    assert repo.open_links(T1) == []
    assert readiness_caps([bench.findings.get(T1)], repo) == {}


@pytest.mark.asyncio
async def test_open_no_challenge_link_does_not_block_settling(bench: Bench) -> None:
    await _review(bench, "rf_pipeline_supported")
    # a second review of the same target under another key (the rule pack re-hashed with the
    # same value): a key that already has a stored review is never written again (S1)
    same = ReviewerConfig.load().settings["page_window"]
    flag = await _review(bench, "rf_agentic_mismatch", settings={"page_window": same})
    (flag_finding,) = flag.findings
    assert flag_finding.type == "source_mismatch"
    repo = _repo(bench)
    assert repo.open_links(T1) == [(flag_finding.finding_id, 1)]
    assert readiness_caps([bench.findings.get(T1)], repo) == {T1: "Check"}
    await repo.set_dispute_state(T1, "disputed")
    assert await resolve_by_human(repo, T1, review_finding_id=flag_finding.finding_id)
    # the no-challenge link is still open, yet no flag is: the dispute is resolved
    states = {r.verdict: r.state for r in repo.links(T1)}
    assert states == {"supported": "open", "not_supported": "resolved_by_human"}
    assert _dispute(bench) == "resolved"
    assert readiness_caps([bench.findings.get(T1)], repo) == {}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("round_one", "escalated"),
    [("rf_pipeline_supported", []), ("rf_agentic_mismatch", [T1])],
)
async def test_round_two_flag_escalates_only_after_a_round_one_flag(
    bench: Bench, round_one: str, escalated: list[str]
) -> None:
    await _review(bench, round_one)
    # the round-2 envelope the coordinator receives. The recorded replay carries no round
    # fields (they change the request), and a store-less run writes no extra round-1 link;
    # the coordinator reads only the envelope and its RoundInfo.
    second = await _review(bench, "rf_agentic_mismatch", store=NoStore())
    assert [f.type for f in second.findings] == ["source_mismatch"]
    repo = _repo(bench)
    info = RoundInfo(2, "COR-SYN-RV-10B")
    assert sorted(earlier_flags(second, repo, round_info=info)) == escalated
    fx = await apply_review_effects(second, repo, round_info=info)
    assert fx.escalated == escalated
    assert fx.follow_up_allowed is False


@pytest.mark.asyncio
@pytest.mark.parametrize("bench", [lead_time_with_values], indirect=True)
async def test_disagreement_link_is_a_flag(bench: Bench) -> None:
    """RC-19: the reviewer said supported, the checker unsupported. The blocking
    `reviewer_disagreement` must reach the coordinator as a flag, not as a no-challenge link."""
    env = await _review(bench, "rf_pipeline_checker_disagrees")
    (finding,) = env.findings
    assert (finding.type, finding.payload["reviewer_verdict"]) == (
        "reviewer_disagreement",
        "supported",
    )
    repo = _repo(bench)
    (row,) = repo.links(T1)
    assert row.verdict != "supported"
    assert repo.open_links(T1) == [(finding.finding_id, 1)]
    assert readiness_caps([bench.findings.get(T1)], repo) == {T1: "Check"}


@pytest.mark.asyncio
async def test_inconclusive_outcome_writes_no_link(bench: Bench) -> None:
    """S2: a budget-cut `review_inconclusive` is no cache entry and no RC-15 cap; its
    EVIDENCE_INSUFFICIENT open item still goes to a person."""
    env = await _review(bench, "rf_agentic_budget")
    assert [f.type for f in env.findings] == ["review_inconclusive"]
    assert "EVIDENCE_INSUFFICIENT" in {str(i.reason_code) for i in env.open_items}
    assert bench.links() == []


@pytest.mark.asyncio
@pytest.mark.parametrize("bench", [lead_time_with_values], indirect=True)
async def test_checker_failure_writes_no_link(bench: Bench) -> None:
    """S3: the checker was down, so the second signal is n/a by accident; a later run with the
    checker back must ask again, not be served this review."""
    name = "rf_pipeline_checker_disagrees"
    recorded = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    model_only = ReplayTransport(
        [i for i in recorded["interactions"] if i["request"]["path"] != "/v1/check"]
    )
    gateway = gateway_over(CheckerRouter(model_only, FakeChecker(down=True).transport()), "cloud")
    env = await _review(bench, name, llm=gateway)
    (finding,) = env.findings
    assert finding.payload["second_signal"]["label"] == "n/a"
    assert bench.links() == []


def _checker_gateway(scenario: str, *, down: bool) -> tuple[LLMGateway, FakeOpenAIServer]:
    """The scenario's scripted model replies, with the checker service up or down."""
    server = FakeOpenAIServer().script(*SCENARIOS[scenario].replies)
    checker = FakeChecker(down=down).transport()
    return gateway_over(CheckerRouter(server.transport(), checker), "cloud"), server


@pytest.mark.asyncio
@pytest.mark.parametrize("bench", [lead_time_with_values], indirect=True)
async def test_a_flag_without_a_cacheable_link_is_still_visible(bench: Bench) -> None:
    """R2-1: the checker was down, so the review is not cacheable, but its flag must still
    reach the coordinator: one open flag link under a key the cache can never serve. A later
    run with the checker back is not served it."""
    on = {"second_signal.enabled": True}
    gateway, _ = _checker_gateway("rf_agentic_mismatch", down=True)
    env = await _review(bench, "rf_agentic_mismatch", llm=gateway, settings=on)
    (finding,) = env.findings
    assert finding.type == "source_mismatch"
    assert finding.payload["second_signal"]["label"] == "n/a"
    (row,) = bench.links()
    assert (row["review_finding_id"], row["state"], row["verdict"]) == (
        finding.finding_id,
        "open",
        "not_supported",
    )
    assert ":noserve:" in row["cache_key"]
    repo = _repo(bench)
    assert repo.open_links(T1) == [(finding.finding_id, 1)]
    assert readiness_caps([bench.findings.get(T1)], repo) == {T1: "Check"}
    bench.persist(env)
    gateway, server = _checker_gateway("rf_agentic_mismatch", down=False)
    again = await _review(bench, "rf_agentic_mismatch", llm=gateway, settings=on)
    assert server.requests  # asked the model again
    rc14 = [c for c in again.checks_run if c.check_id == "RC-14"]
    assert [c.result for c in rc14][:1] == ["skipped"]
    assert rc14[0].message.endswith("no stored review")
