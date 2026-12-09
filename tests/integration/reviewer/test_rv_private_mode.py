"""Private mode (DOC3-RC §P.13 row 17, §P.3.5 pre_core step 7, RC-18, E11) on the fake local
endpoint: local-safe flat schemas, two-step answers, the MODEL_UNAVAILABLE path (never another
provider), `ctx.fetch is None`, a missing snapshot page, the same_model cap and the private budgets.

The reference-box run with the real local model is Yash's (DOC4 A10 row 17, SP10).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from amber.core.contract.evidence import Evidence, Locator
from amber.core.contract.ids import evidence_id
from amber.core.contract.registries import EvidenceSide, EvidenceTier
from amber.core.contract.tasks.reviewer import InconclusivePayload, ReviewFindingsTask
from amber.core.llm import LLMGateway
from amber.core.llm.egress_stub import StubEgressGuard, stub_http_client_factory
from amber.core.llm.models import ModelEntry
from amber.specialists.reviewer import ReviewerSpecialist, ids
from amber.specialists.reviewer.models import ItemSession, RunState
from amber.specialists.reviewer.tools import item_brief
from tests.integration.reviewer.rv_harness import SCOPE_A, SCOPE_B, producer_finding
from tests.integration.reviewer.rv_model_harness import (
    DOC_QUOTE,
    EvidenceFindings,
    make_ctx,
    run_model_tool,
)
from tests.integration.reviewer.rv_replays import (
    EV_LEAD,
    EV_RATING,
    LEAD_QUOTE,
    OWN_LEAD,
    OWN_RATING,
    RATING_QUOTE,
    REVIEW_SS,
    SS_TRUE,
    T1,
    T2,
    _agentic,  # pyright: ignore[reportPrivateUsage]
    _flat,  # pyright: ignore[reportPrivateUsage]
)
from tests.unit.llm.fake_openai import FakeOpenAIServer, Reply
from tests.unit.llm.helpers import ENV, counter_ids, fixed_clock, standard_models

ROOT = Path(__file__).resolve().parents[3]
CLOUD_HOSTS = {"api.openai.com", "api.anthropic.com"}
RC18_TEXT = "not reviewed by the model; check this finding against its evidence"


def _gateway(
    server: FakeOpenAIServer, health: Callable[[ModelEntry], bool] | None = None
) -> tuple[LLMGateway, StubEgressGuard]:
    guard = StubEgressGuard()
    gateway = LLMGateway(
        standard_models(),
        "private",
        get_http_client=stub_http_client_factory(guard, server.transport()),
        health=health,
        environ=ENV,
        clock=fixed_clock(),
        new_id=counter_ids(),
    )
    return gateway, guard


def _up_for(calls: int) -> Callable[[ModelEntry], bool]:
    """A local model that answers `calls` chat calls, then is reported down."""
    seen = [0]

    def health(entry: ModelEntry) -> bool:
        seen[0] += 1
        return seen[0] <= calls

    return health


def _two_step(quote: str, own: str) -> list[Reply]:
    """A local reviewer's step A free text, then step B in the flat schema (all TRUE)."""
    return [
        Reply(
            content=f"QUOTE: {quote} ({own})\nR-SS-1: TRUE\nR-SS-2: TRUE\nR-SS-3: TRUE\n"
            "R-SS-4: TRUE\nR-ANY-0: TRUE\nREASON: the line states it."
        ),
        _flat(SS_TRUE, [own], "the line states it."),
    ]


def _target(severity: str = "review") -> EvidenceFindings:
    store = EvidenceFindings()
    store.add_cited(
        producer_finding(
            T1,
            "lead_time.lead_time_estimate",
            payload={"item_id": "SYN-IT-GEN"},
            kind="judgment",
            severity=severity,
        ).model_copy(update={"statement": "Lead time for the switchgear is 14 weeks ARO."}),
        [EV_LEAD],
        SCOPE_B,
    )
    return store


def _two_targets() -> EvidenceFindings:
    store = _target()
    store.add_cited(
        producer_finding(T2, "compliance.verdict", payload={}, kind="judgment").model_copy(
            update={"statement": "The switchgear is rated 480 V."}
        ),
        [EV_RATING],
        SCOPE_A,
    )
    return store


def _no_cloud(server: FakeOpenAIServer, guard: StubEgressGuard) -> None:
    assert not CLOUD_HOSTS & set(server.hosts), server.hosts
    assert not CLOUD_HOSTS & {str(i) for i in guard.intents}, guard.intents
    assert set(server.hosts) <= {"llm:8080"}


# --- MODEL_UNAVAILABLE (RC-18) -------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["pipeline", "agentic"])
@pytest.mark.parametrize("severity", ["review", "blocking"])
async def test_model_unavailable_is_rc18_needs_human_and_never_another_provider(
    mode: str, severity: str
) -> None:
    server = FakeOpenAIServer()
    gateway, guard = _gateway(server, health=lambda entry: False)
    run = await run_model_tool(
        _target(severity), REVIEW_SS, tool=ids.REVIEW_FINDINGS, mode=mode, llm=gateway, private=True
    )
    env = run.envelope
    assert env.status == "needs_human"
    (error,) = env.errors
    assert (error.code, error.retryable) == ("MODEL_UNAVAILABLE", True)
    (finding,) = env.findings
    assert finding.type == "review_inconclusive"
    payload = InconclusivePayload.model_validate(finding.payload)
    assert payload.reason == "model_unavailable"
    assert finding.target_finding_ids == [T1]
    (item,) = env.open_items
    assert item.reason_code == "REVIEW_CHALLENGE"
    assert RC18_TEXT in item.question.lower()
    assert item.blocking is (severity == "blocking")
    assert "RC-18" in env.review.reason_codes
    assert [c.result for c in env.checks_run if c.check_id == "RC-18"] == ["fail"]
    # the outcome cites recomputable RC-18 evidence (rv.gate.v1), verified by the real verifier
    (ev,) = env.evidence
    assert (ev.tier, ev.verified) == ("computed", True)
    # zero attempts anywhere: not the local host, not a cloud provider
    assert server.requests == []
    assert server.hosts == []
    assert guard.intents == []


@pytest.mark.asyncio
async def test_one_unit_down_the_other_item_is_still_released() -> None:
    """Units run one at a time in private; T2's item (sorted first) gets its two-step answer,
    then the model goes down and T1's unit ends alone (no TaskGroup cancel)."""
    server = FakeOpenAIServer().script(*_two_step(RATING_QUOTE, OWN_RATING))
    gateway, guard = _gateway(server, health=_up_for(2))
    task = REVIEW_SS | {"target_finding_ids": [T1, T2]}
    run = await run_model_tool(
        _two_targets(), task, tool=ids.REVIEW_FINDINGS, mode="pipeline", llm=gateway, private=True
    )
    env = run.envelope
    by_target = {f.target_finding_ids[0]: f for f in env.findings}
    assert by_target[T2].type == "no_challenge_raised"
    assert by_target[T1].type == "review_inconclusive"
    assert by_target[T1].payload["reason"] == "model_unavailable"
    assert env.status == "needs_human"
    assert [e.code for e in env.errors] == ["MODEL_UNAVAILABLE"]
    (item,) = env.open_items
    assert (item.reason_code, item.finding_ids[1:]) == ("REVIEW_CHALLENGE", [T1])
    assert len(server.requests) == 2
    _no_cloud(server, guard)


@pytest.mark.asyncio
async def test_second_trial_outage_does_not_release_the_first_answer() -> None:
    """A blocking target needs the RC-17 second trial; the model is down by then: RC-18, the
    first `supported` is not released as decided and the run goes on to needs_human."""
    server = FakeOpenAIServer().script(*_two_step(LEAD_QUOTE, OWN_LEAD))
    gateway, guard = _gateway(server, health=_up_for(2))
    run = await run_model_tool(
        _target("blocking"),
        REVIEW_SS,
        tool=ids.REVIEW_FINDINGS,
        mode="pipeline",
        llm=gateway,
        private=True,
    )
    env = run.envelope
    (finding,) = env.findings
    payload = InconclusivePayload.model_validate(finding.payload)
    assert (payload.reason, payload.verdicts_seen) == ("model_unavailable", ["supported"])
    (item,) = env.open_items
    assert (item.reason_code, item.blocking) == ("REVIEW_CHALLENGE", True)
    assert env.status == "needs_human"
    assert [e.code for e in env.errors] == ["MODEL_UNAVAILABLE"]
    rc18 = [c for c in env.checks_run if c.check_id == "RC-18"]
    assert [c.message for c in rc18] == [
        "model unavailable (second trial): not reviewed by the model"
    ]
    assert len(server.requests) == 2  # trial 1 only
    _no_cloud(server, guard)


# --- a working local model -----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_local_safe_schema_two_steps_no_fetch_and_same_model_cap() -> None:
    server = FakeOpenAIServer().script(*_two_step(LEAD_QUOTE, OWN_LEAD))
    gateway, guard = _gateway(server)
    task = {"target_finding_ids": [T1], "check_kinds": ["source_support"]}  # producer unknown
    run = await run_model_tool(
        _target(), task, tool=ids.REVIEW_FINDINGS, mode="pipeline", llm=gateway, private=True
    )
    env = run.envelope
    assert run.ctx.fetch is None
    # two steps: free text, then rv_format into the committed local-safe flat schema
    step_a, step_b = server.requests
    assert "response_format" not in step_a
    sent = step_b["response_format"]["json_schema"]["schema"]
    local = json.loads((ROOT / "schemas/local/reviewer_source_support.json").read_text())
    assert sent == local
    assert "rv_core_local@v1#" in env.run.prompt_version
    assert "rv_format@v1#" in env.run.prompt_version
    # no producer model given: label same_model, RC-10 caps the band
    (finding,) = env.findings
    assert finding.type == "no_challenge_raised"
    assert finding.payload["heterogeneity"] == "same_model"
    assert "same_family_cap" in finding.confidence.method
    assert finding.confidence.band == "low"
    assert "RC-10" in env.review.reason_codes
    _no_cloud(server, guard)


# --- E11: snapshot page missing ------------------------------------------------------------------


def _web_target() -> EvidenceFindings:
    """T1 citing a web page whose snapshot copy is not in the run's documents."""
    web = Evidence(
        evidence_id=evidence_id(["producer", "web", "D-SYN-RV-WEB"]),
        tier=EvidenceTier.MANUFACTURER_WEB,
        side=EvidenceSide.CLAIM,
        document_id="D-SYN-RV-WEB",
        document_version_hash="sha-D-SYN-RV-WEB",
        locator=Locator(page=1, bbox=None),
        url="https://manufacturer.example/switchgear",
        content_hash="c-web",
        quote="Lead time 14 weeks ARO",
        verified=True,
    )
    store = EvidenceFindings()
    store.add_cited(
        producer_finding(T1, "lead_time.lead_time_estimate", payload={}, kind="judgment"),
        [web],
        SCOPE_B,
    )
    return store


async def _web_run(web_mode: str) -> tuple[Any, FakeOpenAIServer, StubEgressGuard, Any]:
    server = FakeOpenAIServer()
    gateway, guard = _gateway(server, health=lambda entry: False)
    ctx = make_ctx(
        _web_target(),
        REVIEW_SS,
        tool=ids.REVIEW_FINDINGS,
        mode="pipeline",
        llm=gateway,
        private=True,
    )
    ctx = replace(ctx, profile=ctx.profile.model_copy(update={"web_mode": web_mode}))
    env = await ReviewerSpecialist().run(ids.REVIEW_FINDINGS, ctx.request, ctx)
    return env, server, guard, ctx


@pytest.mark.asyncio
@pytest.mark.parametrize("web_mode", ["OFFLINE_SNAPSHOT", "OFFLINE_SNAPSHOT_ONLY"])
async def test_missing_snapshot_page(web_mode: str) -> None:
    """E11: in a snapshot profile (the private profile is OFFLINE_SNAPSHOT_ONLY) the target's
    cited web page has no snapshot copy; `ctx.fetch` is None, nothing is fetched and no model is
    asked."""
    env, server, guard, ctx = await _web_run(web_mode)
    assert ctx.fetch is None
    (finding,) = env.findings
    assert finding.type == "review_inconclusive"
    assert InconclusivePayload.model_validate(finding.payload).reason == "snapshot_page_missing"
    (item,) = env.open_items
    assert (item.reason_code, item.blocking) == ("EVIDENCE_INSUFFICIENT", False)
    assert [c.result for c in env.checks_run if c.check_id == "E11"] == ["fail"]
    assert env.status == "abstained"
    assert server.requests == []
    assert guard.intents == []


@pytest.mark.asyncio
async def test_online_mode_never_reports_snapshot_page_missing() -> None:
    """ONLINE keeps the earlier path: the target becomes a model item, never
    `snapshot_page_missing`. Pinned as it is today: the pipeline's `read_page` of the unreadable
    cited document raises KeyError and the run errors with `other` (a pre-10f gap)."""
    env, _, _, _ = await _web_run("ONLINE")
    assert not [c for c in env.checks_run if c.check_id == "E11"]
    assert env.findings == []
    assert env.status == "error"
    assert [(e.code, e.message) for e in env.errors] == [("other", "KeyError: 'D-SYN-RV-WEB'")]


# --- private budgets (pre_core step 7) -----------------------------------------------------------


async def _plan(
    store: EvidenceFindings, *, mode: str, private: bool, max_context: int | None = None
) -> tuple[Any, RunState, ReviewerSpecialist, Any]:
    server = FakeOpenAIServer()
    gateway, _ = _gateway(server)
    ctx = make_ctx(
        store, REVIEW_SS, tool=ids.REVIEW_FINDINGS, mode=mode, llm=gateway, private=private
    )
    if max_context is not None:
        ctx = replace(ctx, profile=ctx.profile.model_copy(update={"max_context": max_context}))
    spec = ReviewerSpecialist()
    task = ReviewFindingsTask.model_validate(REVIEW_SS)
    state = await spec.pre_core(ids.REVIEW_FINDINGS, task, ctx)
    return spec.plan_core(ctx), state, spec, ctx


def _two_pages() -> EvidenceFindings:
    """T1 citing two pages of one document (the private page window is then 0)."""
    store = EvidenceFindings()
    store.add_cited(
        producer_finding(T1, "lead_time.lead_time_estimate", payload={}, kind="judgment"),
        [
            EV_LEAD,
            EV_LEAD.model_copy(
                update={
                    "evidence_id": "E-SYN-RV-P1",
                    "locator": Locator(page=1, bbox=None),
                    "quote": "Quotation SYN-Q-88",
                }
            ),
        ],
        SCOPE_B,
    )
    return store


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mode", "private", "tools"),
    [("agentic", True, 3), ("pipeline", True, 4), ("agentic", False, 4)],
)
async def test_private_tools_per_trial(mode: str, private: bool, tools: int) -> None:
    plan, *_ = await _plan(_target(), mode=mode, private=private)
    (unit,) = plan.units
    assert unit.sub_budget.caps.tools == tools


@pytest.mark.asyncio
async def test_pipeline_multi_span_budget_covers_all_spans() -> None:
    plan, *_ = await _plan(_two_pages(), mode="pipeline", private=False)
    (unit,) = plan.units
    assert unit.sub_budget.caps.tools == 6


@pytest.mark.asyncio
async def test_private_page_window_is_zero_unless_one_page_is_cited() -> None:
    _, one, _, _ = await _plan(_target(), mode="agentic", private=True)
    assert [i.window for i in one.items.values()] == [1]
    _, two, _, _ = await _plan(_two_pages(), mode="agentic", private=True)
    assert [i.window for i in two.items.values()] == [0]
    _, cloud, _, _ = await _plan(_two_pages(), mode="agentic", private=False)
    assert [i.window for i in cloud.items.values()] == [1]


@pytest.mark.asyncio
async def test_private_span_budget_bounds_the_brief() -> None:
    _, state, _, _ = await _plan(_target(), mode="agentic", private=True)
    (item,) = state.items.values()
    assert item.span_tokens == 6000  # max_context not configured: the cap
    _, cloud, _, _ = await _plan(_target(), mode="agentic", private=False)
    assert next(iter(cloud.items.values())).span_tokens is None
    # a context too small for the prompt leaves no room for spans: the brief shows none
    _, tight, _, _ = await _plan(_target(), mode="agentic", private=True, max_context=10)
    (small,) = tight.items.values()
    assert small.span_tokens == 0
    assert tight.rubric is not None
    assert "<<SPAN" not in item_brief(ItemSession(item=small), tight.rubric)
    assert "<<SPAN" in item_brief(ItemSession(item=item), tight.rubric)
    rows = [c for c in tight.checks_run if c.check_id == "PRIVATE-BUDGET"]
    assert sorted(str(r.location) for r in rows) == sorted(["run", small.item_id])


def test_parallel_units_comes_from_the_rule_pack() -> None:
    assert ReviewerSpecialist.max_parallel_units == 4
    assert ReviewerSpecialist.isolate_model_unavailable is True


@pytest.mark.asyncio
async def test_agentic_outage_after_submit_verdict_keeps_the_answer() -> None:
    """The AgentLoop ends pass 1 only on a turn with no tool call: the model goes down on the
    turn after `submit_verdict`. The submitted answer is kept (no RC-18), with a check row."""
    replies = _agentic(T1, SS_TRUE, doc=DOC_QUOTE, page=2, quote=LEAD_QUOTE)[:3]
    server = FakeOpenAIServer().script(*replies)
    gateway, guard = _gateway(server, health=_up_for(3))
    run = await run_model_tool(
        _target(),
        REVIEW_SS,
        tool=ids.REVIEW_FINDINGS,
        mode="agentic",
        llm=gateway,
        private=True,
        settings={"budget.tools_per_trial_private": 5},  # room for the turn after the submit
    )
    env = run.envelope
    (finding,) = env.findings
    assert finding.type == "no_challenge_raised"
    assert "RC-18" not in env.review.reason_codes
    rows = [(c.result, c.message) for c in env.checks_run if c.check_id == "RC-18"]
    assert rows == [("skipped", "outage after submit_verdict; answer kept")]
    # the outage stays on record; nothing is left undecided
    assert [e.code for e in env.errors] == ["MODEL_UNAVAILABLE"]
    assert env.status == "complete"
    assert len(server.requests) == 3
    _no_cloud(server, guard)
