"""RC-14 review cache (DOC3-RC §P.5 cache key, §P.3.5 pre_core step 4 / post_core step 7, E30;
§P.11 `test_cache.py`). Run 1 asks the model over a recorded replay and stores an open
`ReviewLink` with its cache key in a real SQLite store; the run's findings and evidence are then
persisted into `ctx.findings` (as the shell's ResultRepo would). Run 2 with the same key serves
the stored review: no model call, an RC-14 `cache_hit` row, the same finding ids. Any key input
that changes (model, rubric, rule pack) misses and asks the model again."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import select

from amber.core.contract.envelope import Access, CheckRun, Envelope
from amber.core.llm import LLMGateway
from amber.core.llm.egress_stub import StubEgressGuard, stub_http_client_factory
from amber.core.store import ScopeGuard, Store, open_store, output_hash, sqlite_url
from amber.core.store.schema_reviewer import reviewer_review_link as link_table
from amber.core.wiring import StoreHandle
from amber.specialists.reviewer import ids
from amber.specialists.reviewer import specialist as rv_specialist
from amber.specialists.reviewer.config import ReviewerConfig
from amber.specialists.reviewer.specialist import ReviewerSpecialist
from tests.fakes import FakeEventSink
from tests.integration.reviewer.rv_model_harness import (
    SCOPE_A,
    EvidenceFindings,
    ModelRun,
    make_ctx,
    replay_gateway,
    run_model_tool,
)
from tests.integration.reviewer.rv_replays import (
    OWN_LEAD,
    REVIEW_SS,
    SCENARIOS,
    T1,
    lead_time_target,
)
from tests.integration.toy.toy import NoStore
from tests.unit.llm.fake_openai import FakeOpenAIServer
from tests.unit.llm.helpers import ENV, cloud, counter_ids, fixed_clock, local, models_file

SUPPORTED = "rf_pipeline_supported"
ACCESS = Access(roles=["procurement_manager"], price_view=False)


@dataclass
class Bench:
    store: Store
    findings: EvidenceFindings

    def handle(self) -> StoreHandle:
        guard = ScopeGuard.for_run(self.findings.scopes, ACCESS)
        return StoreHandle(store=self.store, guard=guard, write_scope=SCOPE_A)

    def links(self) -> list[Mapping[str, Any]]:
        with self.store.read() as conn:
            rows = conn.execute(select(link_table).order_by(link_table.c.review_finding_id))
            return [dict(r) for r in rows.mappings().all()]

    def persist(self, env: Envelope) -> None:
        """What the shell stores for run 1: its findings and the evidence they cite."""
        evidence = {e.evidence_id: e for e in env.evidence}
        for f in env.findings:
            self.findings.add_cited(f, [evidence[e] for e in f.evidence_ids], SCOPE_A)


@pytest_asyncio.fixture
async def bench(tmp_path: Path) -> AsyncIterator[Bench]:
    store = await open_store(sqlite_url(tmp_path / "rv_cache.db"))
    try:
        yield Bench(store, lead_time_target())
    finally:
        await store.stop()
        store.close()


async def _run(
    bench: Bench,
    llm: LLMGateway,
    *,
    settings: Mapping[str, Any] | None = None,
    store: Any = None,
) -> ModelRun:
    return await run_model_tool(
        bench.findings,
        REVIEW_SS,
        tool=ids.REVIEW_FINDINGS,
        mode="pipeline",
        llm=llm,
        settings=settings,
        store=bench.handle() if store is None else store,
    )


async def _first_run(bench: Bench) -> ModelRun:
    gateway, replay = replay_gateway(SUPPORTED, "cloud")
    run = await _run(bench, gateway)
    assert replay.remaining == 0
    bench.persist(run.envelope)
    return run


def _scripted(models: Any = None) -> tuple[LLMGateway, FakeOpenAIServer]:
    """A gateway over the fake server answering like the recorded supported review."""
    server = FakeOpenAIServer().script(*SCENARIOS[SUPPORTED].replies)
    gateway = LLMGateway(
        models if models is not None else _models("beta-reviewer-1"),
        "cloud",
        get_http_client=stub_http_client_factory(StubEgressGuard(), server.transport()),
        environ=ENV,
        clock=fixed_clock(),
        new_id=counter_ids(),
    )
    return gateway, server


def _models(reviewer_model_id: str) -> Any:
    producers = {a: cloud(a) for a in ("small", "mid", "strong", "vlm")}
    reviewer = cloud("reviewer", "byok:beta", "beta", model_id=reviewer_model_id)
    return models_file(
        {"cloud": producers | {"reviewer": reviewer, "checker": local("checker")}},
    )


def _llm_calls(run: ModelRun) -> int:
    return len([e for e in run.sink.events if e.kind == "llm.call"])


def _rc14(env: Envelope) -> list[CheckRun]:
    return [c for c in env.checks_run if c.check_id == ids.RC_14]


@pytest.mark.asyncio
async def test_same_key_hit(bench: Bench) -> None:
    first = await _first_run(bench)
    env1 = first.envelope
    (finding,) = env1.findings
    assert finding.type == "no_challenge_raised"
    (miss,) = _rc14(env1)
    assert (miss.result, miss.location) == ("skipped", f"{T1}:source_support")
    assert miss.message.endswith("no stored review")
    (row,) = bench.links()
    assert (row["review_finding_id"], row["target_finding_id"]) == (finding.finding_id, T1)
    assert (row["state"], row["verdict"], row["heterogeneity"]) == (
        "open",
        "supported",
        "different_family",
    )
    assert (row["round_no"], row["scope_id"], row["result_id"]) == (1, SCOPE_A, first.ctx.run_id)
    assert len(row["cache_key"]) == 64
    assert row["target_output_hash"] == output_hash(bench.findings.get(T1))

    gateway, replay = replay_gateway(SUPPORTED, "cloud")  # never touched on a hit
    second = await _run(bench, gateway)
    env2 = second.envelope
    assert _llm_calls(second) == 0
    assert replay.remaining == 1
    (hit,) = _rc14(env2)
    assert (hit.result, hit.message) == ("pass", f"cache_hit key={row['cache_key'][:8]}")
    assert [f.finding_id for f in env2.findings] == [finding.finding_id]
    assert [e.evidence_id for e in env2.evidence] == [e.evidence_id for e in env1.evidence]
    assert env2.status == env1.status == "complete"
    assert ids.RC_14 in env2.review.reason_codes
    assert env2.open_items == env1.open_items
    assert len(bench.links()) == 1  # a hit writes no new link


@pytest.mark.asyncio
async def test_hit_rebuilds_the_open_item_of_a_flag(bench: Bench) -> None:
    """A served flag gives the same REVIEW_CHALLENGE as the model run (shared helper)."""
    gateway, replay = replay_gateway("rf_agentic_mismatch", "cloud")
    first = await run_model_tool(
        bench.findings,
        REVIEW_SS,
        tool=ids.REVIEW_FINDINGS,
        mode="agentic",
        llm=gateway,
        store=bench.handle(),
    )
    assert replay.remaining == 0
    env1 = first.envelope
    assert [f.type for f in env1.findings] == ["source_mismatch"]
    bench.persist(env1)
    gateway, _ = _scripted()
    second = await run_model_tool(
        bench.findings,
        REVIEW_SS,
        tool=ids.REVIEW_FINDINGS,
        mode="agentic",
        llm=gateway,
        store=bench.handle(),
    )
    env2 = second.envelope
    assert _llm_calls(second) == 0
    assert [c.result for c in _rc14(env2)] == ["pass"]
    assert [f.finding_id for f in env2.findings] == [f.finding_id for f in env1.findings]
    assert env2.open_items == env1.open_items
    assert (env2.status, env1.status) == ("needs_human", "needs_human")
    assert {"RC-2", ids.RC_14} <= set(env2.review.reason_codes)


@pytest.mark.asyncio
async def test_model_change_misses(bench: Bench) -> None:
    await _first_run(bench)
    gateway, server = _scripted(_models("beta-reviewer-2"))
    second = await _run(bench, gateway)
    env2 = second.envelope
    assert _llm_calls(second) == 1
    assert len(server.requests) == 1
    (miss, *rest) = _rc14(env2)
    assert miss.result == "skipped"
    assert miss.message.endswith("no stored review")
    assert [f.type for f in env2.findings] == ["no_challenge_raised"]
    # same family, same answers: the same content-derived finding id, and the link PK is
    # (review_finding_id, target_finding_id), so the new key cannot be stored (CR candidate).
    # The run is not failed by it.
    assert [(c.result, "IntegrityError" in c.message) for c in rest] == [("fail", True)]
    assert env2.status == "complete"


@pytest.mark.asyncio
async def test_rule_pack_change_misses(bench: Bench) -> None:
    await _first_run(bench)
    view = ReviewerConfig.load().settings
    gateway, _ = _scripted()
    # the same value under a re-hashed rule pack: only `rule_pack_hash` differs
    second = await _run(bench, gateway, settings={"page_window": view["page_window"]})
    assert _llm_calls(second) == 1
    assert next(c.result for c in _rc14(second.envelope)) == "skipped"


@pytest.mark.asyncio
async def test_rubric_change_misses(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    await _first_run(bench)
    real = ReviewerConfig.from_views

    def other_rubric(rulepack: Any, *args: Any, **kwargs: Any) -> ReviewerConfig:
        cfg = real(rulepack, *args, **kwargs)
        return replace(cfg, rubric=cfg.rubric.model_copy(update={"sha256": "0" * 64}))

    monkeypatch.setattr(rv_specialist.ReviewerConfig, "from_views", other_rubric)
    gateway, _ = _scripted()
    second = await _run(bench, gateway)
    assert _llm_calls(second) == 1
    assert next(c.result for c in _rc14(second.envelope)) == "skipped"


@pytest.mark.asyncio
async def test_reviewer_disabled_skips_the_cache(bench: Bench) -> None:
    """D7: with `reviewer.enabled=false` (A2) no lookup runs, cached or not."""
    await _first_run(bench)
    gateway, server = _scripted()
    sink = FakeEventSink()
    ctx = make_ctx(
        bench.findings,
        REVIEW_SS,
        tool=ids.REVIEW_FINDINGS,
        mode="pipeline",
        llm=gateway,
        sink=sink,
        store=bench.handle(),
    )
    ctx = replace(
        ctx, profile=ctx.profile.model_copy(update={"flags": {"reviewer.enabled": False}})
    )
    env = await ReviewerSpecialist().run(ids.REVIEW_FINDINGS, ctx.request, ctx)
    assert not server.requests
    assert _rc14(env) == []
    assert [c.result for c in env.checks_run if c.check_id == "A2"] == ["skipped"]
    assert env.findings == []


@pytest.mark.asyncio
async def test_inconclusive_review_is_not_cached(bench: Bench) -> None:
    """S2: an inconclusive outcome writes no link, so the same request asks the model again."""
    gateway, _ = replay_gateway("rf_agentic_budget", "cloud")
    first = await run_model_tool(
        bench.findings,
        REVIEW_SS,
        tool=ids.REVIEW_FINDINGS,
        mode="agentic",
        llm=gateway,
        store=bench.handle(),
    )
    assert [f.type for f in first.envelope.findings] == ["review_inconclusive"]
    assert bench.links() == []
    bench.persist(first.envelope)
    gateway, replay = replay_gateway("rf_agentic_budget", "cloud")
    second = await run_model_tool(
        bench.findings,
        REVIEW_SS,
        tool=ids.REVIEW_FINDINGS,
        mode="agentic",
        llm=gateway,
        store=bench.handle(),
    )
    assert replay.remaining == 0  # the model was asked again
    (miss,) = _rc14(second.envelope)
    assert miss.message.endswith("no stored review")


@pytest.mark.asyncio
async def test_unreadable_cached_finding_misses(bench: Bench) -> None:
    """A link whose finding was never stored (e.g. the verifier dropped it) is not served."""
    await _first_run(bench)
    bench.findings.rows.clear()
    bench.findings.rows.update(lead_time_target().rows)
    gateway, _ = _scripted()
    second = await _run(bench, gateway)
    assert _llm_calls(second) == 1
    # S1: the key already has rows, so nothing is saved (no second write, no failed insert)
    (miss,) = _rc14(second.envelope)
    assert "stored finding not readable" in miss.message
    assert len(bench.links()) == 1


@pytest.mark.asyncio
async def test_a_failing_cached_read_is_a_miss_not_a_run_failure(bench: Bench) -> None:
    """N4: reading a cached finding's evidence raises (here ValueError): a skipped RC-14 row,
    the model is asked, the run does not fail."""
    await _first_run(bench)
    real = bench.findings.evidence

    def broken(evidence_id: str) -> Any:
        if evidence_id == OWN_LEAD:  # the reviewer's own quote that run 1's finding cites
            raise ValueError("corrupt evidence row")
        return real(evidence_id)

    bench.findings.evidence = broken  # type: ignore[method-assign]
    gateway, _ = _scripted()
    second = await _run(bench, gateway)
    assert second.envelope.status == "complete"
    assert _llm_calls(second) == 1
    (miss,) = _rc14(second.envelope)
    assert miss.result == "skipped"
    assert "stored finding not readable" in miss.message


@pytest.mark.asyncio
async def test_a_broken_store_handle_surfaces(bench: Bench) -> None:
    """N1: only NoStore's "no tables" errors mean "store unavailable"; a TypeError from a
    miswired store is a bug and fails the run."""

    class Miswired:
        write_scope = SCOPE_A

        def repo(self, repo_type: Any) -> Any:
            raise TypeError("repo() got an unexpected argument")

    gateway, _ = replay_gateway(SUPPORTED, "cloud")
    run = await _run(bench, gateway, store=Miswired())
    assert run.envelope.status == "error"


@pytest.mark.asyncio
async def test_no_store_logs_one_skipped_row(bench: Bench) -> None:
    gateway, replay = replay_gateway(SUPPORTED, "cloud")
    run = await _run(bench, gateway, store=NoStore())
    assert replay.remaining == 0
    (row,) = _rc14(run.envelope)
    assert (row.result, row.location) == ("skipped", "run")
    assert row.message.startswith("store unavailable")
    assert bench.links() == []
