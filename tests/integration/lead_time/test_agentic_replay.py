"""Agentic recorded-replay & pipeline-parity tests for lead_time_prediction (DOC4 C8, DOC3 §P.4)."""

from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

import pytest

from amber.core.agent import BudgetHandle, budget_for
from amber.core.contract.registries import ErrorCode, OpenItemReason
from amber.core.llm import RecordingTransport, ReplayTransport
from amber.core.specialist import BudgetCaps, RulePackView, RunContext
from amber.specialists.lead_time.specialist import LeadTimeSpecialist
from tests.integration.toy.replays import gateway_over
from tests.integration.toy.toy import DOC_A, SCOPE_A, make_context
from tests.unit.llm.fake_openai import FakeOpenAIServer, Reply

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "llm" / "lead_time"
RULEPACK = Path("config/rulepacks/lead_time.yaml")

FIVE_CASES = (
    (
        "gen_2000kw_12w",
        "generator_diesel",
        "generator_diesel",
        {"value": 2000, "unit": "kW"},
        "Delivery in 12 weeks ARO.",
    ),
    (
        "ups_1000kva_16w",
        "ups_static",
        "ups_static",
        {"value": 1000, "unit": "kVA"},
        "Delivery in 16 weeks ARO.",
    ),
    (
        "gen_3mw_20w",
        "generator_diesel",
        "generator_diesel",
        {"value": 3, "unit": "MW"},
        "Delivery in 20 weeks ARO.",
    ),
    ("ats_10w", "ats", "ats", None, "Delivery in 10 weeks ARO."),
    (
        "chiller_500ton_24w",
        "chiller",
        "chiller_air_cooled",
        {"value": 500, "unit": "ton_refrigeration"},
        "Delivery in 24 weeks ARO.",
    ),
)


def _estimate_task(
    case_id: str,
    eq_class: str,
    subclass: str,
    rating: Mapping[str, object] | None,
) -> dict[str, object]:
    item: dict[str, object] = {
        "item_id": f"SYN-{case_id}",
        "equipment_class": eq_class,
        "equipment_subclass": subclass,
        "quantity": 1,
        "quote_refs": [{"document_id": DOC_A}],
    }
    if rating is not None:
        item["rating"] = rating
    return {
        "items": [item],
        "ship_to_region": {"country": "US", "postal_code": "20101"},
        "accept_default_milestones": True,
    }


def _quote_text(line: str, today: str) -> str:
    return f"{line}\nValid until: {today}\nQuantity: 1\nTerms: DAP"


def _build_ctx(
    task: Mapping[str, object],
    tool: str,
    mode: str,
    text: str,
    transport: object,
    *,
    tools_cap: int = 8,
) -> RunContext:
    rules = RulePackView.load(RULEPACK)
    rules = replace(rules, values={**rules.values, "quote_slip_default": 0.15})
    caps = BudgetCaps(tools=tools_cap, tokens=40_000, wall_ms=60_000)
    harness = make_context(dict(task), mode=mode, texts={DOC_A: (SCOPE_A, text)})
    profile = harness.ctx.profile.model_copy(
        update={"max_budgets": {"small": caps, "medium": caps, "large": caps}}
    )
    return replace(
        harness.ctx,
        specialist_id="lead_time_prediction",
        tool=tool,
        size="medium",
        mode=mode,  # type: ignore[arg-type]
        llm=gateway_over(transport, "cloud"),  # type: ignore[arg-type]
        rulepack=rules,
        profile=profile,
        budget=BudgetHandle(budget_for("medium", profile.max_budgets), clock=harness.clock),
        scope_ids=frozenset({SCOPE_A}),
        request=harness.ctx.request.model_copy(update={"document_ids": [DOC_A]}),
    )


def _scripted_server_for_case(quote_line: str) -> FakeOpenAIServer:
    duration_quote = quote_line.removeprefix("Delivery in ").removesuffix(" ARO.")
    call1_args = json.dumps({"document_id": DOC_A, "page": 1})
    call2_args = json.dumps(
        {
            "document_id": DOC_A,
            "fields": [
                {"field": "figure", "quote": duration_quote, "page": 1},
                {"field": "clock_phrase", "quote": "ARO", "page": 1},
            ],
        }
    )
    return (
        FakeOpenAIServer()
        .script(Reply(tool_calls=(("c1", "read_page", call1_args),)))
        .script(Reply(tool_calls=(("c2", "lt_extract_quote", call2_args),)))
        .script(Reply(content="Verified quote duration and clock phrase from scoped document."))
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(("case_id", "eq_class", "subclass", "rating", "line"), FIVE_CASES)
async def test_lt_agentic_recorded_replay_parity_five_cases(
    case_id: str,
    eq_class: str,
    subclass: str,
    rating: dict[str, object] | None,
    line: str,
) -> None:
    task = _estimate_task(case_id, eq_class, subclass, rating)
    today = make_context(task).clock.today().isoformat()
    text = _quote_text(line, today)
    spec = LeadTimeSpecialist()

    pipe_ctx = _build_ctx(
        task, "lead_time.estimate_lead_time", "pipeline", text, FakeOpenAIServer().transport()
    )
    pipe_env = await spec.run(pipe_ctx.tool, pipe_ctx.request, pipe_ctx)

    replay = ReplayTransport.load(FIXTURES / f"agentic_{case_id}.json")
    ag_ctx = _build_ctx(task, "lead_time.estimate_lead_time", "agentic", text, replay)
    ag_env = await spec.run(ag_ctx.tool, ag_ctx.request, ag_ctx)

    assert replay.remaining == 0
    assert ag_env.run.mode == "agentic"
    assert pipe_env.run.mode == "pipeline"
    assert "system@v1#" in ag_env.run.prompt_version
    assert "extract_quote@v1#" in ag_env.run.prompt_version
    assert ag_env.status == pipe_env.status
    assert len(ag_env.findings) == len(pipe_env.findings) == 1
    assert ag_env.findings[0].type == pipe_env.findings[0].type == "lead_time.lead_time_estimate"
    assert ag_env.findings[0].subject_key == pipe_env.findings[0].subject_key
    assert ag_env.findings[0].payload == pipe_env.findings[0].payload
    assert all(ev.verified for ev in ag_env.evidence)


@pytest.mark.asyncio
async def test_lt_agentic_check_quote_replay_and_budget_exhaustion() -> None:
    task = {
        "item": {"item_id": "SYN-CHECK", "equipment_class": "generator_diesel", "quantity": 1},
        "quote_ref": {"document_id": DOC_A},
        "accept_default_milestones": True,
    }
    today = make_context(task).clock.today().isoformat()
    text = f"Delivery in 12 weeks ARO.\nValid until: {today}\nQuantity: 1\nTerms: DAP"
    spec = LeadTimeSpecialist()

    replay = ReplayTransport.load(FIXTURES / "agentic_check_quote.json")
    ag_ctx = _build_ctx(task, "lead_time.check_quote", "agentic", text, replay)
    ag_env = await spec.run(ag_ctx.tool, ag_ctx.request, ag_ctx)

    pipe_ctx = _build_ctx(
        task, "lead_time.check_quote", "pipeline", text, FakeOpenAIServer().transport()
    )
    pipe_env = await spec.run(pipe_ctx.tool, pipe_ctx.request, pipe_ctx)

    assert replay.remaining == 0
    assert ag_env.status == pipe_env.status
    assert ag_env.findings[0].subject_key == pipe_env.findings[0].subject_key
    assert ag_env.findings[0].payload == pipe_env.findings[0].payload

    budget_replay = ReplayTransport.load(FIXTURES / "agentic_check_quote_budget.json")
    budget_ctx = _build_ctx(
        task, "lead_time.check_quote", "agentic", text, budget_replay, tools_cap=1
    )
    budget_env = await spec.run(budget_ctx.tool, budget_ctx.request, budget_ctx)
    assert budget_env.status in {"partial", "abstained"}
    assert any(err.code == ErrorCode.BUDGET_EXHAUSTED for err in budget_env.errors)
    assert any(
        item.reason_code == OpenItemReason.EVIDENCE_INSUFFICIENT and not item.blocking
        for item in budget_env.open_items
    )


async def _record() -> None:
    FIXTURES.mkdir(parents=True, exist_ok=True)
    spec = LeadTimeSpecialist()
    for case_id, eq_class, subclass, rating, line in FIVE_CASES:
        task = _estimate_task(case_id, eq_class, subclass, rating)
        today = make_context(task).clock.today().isoformat()
        text = _quote_text(line, today)
        recorder = RecordingTransport(_scripted_server_for_case(line).transport())
        ctx = _build_ctx(task, "lead_time.estimate_lead_time", "agentic", text, recorder)
        env = await spec.run(ctx.tool, ctx.request, ctx)
        assert env.findings, env
        recorder.save(FIXTURES / f"agentic_{case_id}.json", specialist="lead_time", name=case_id)

    cq_task = {
        "item": {"item_id": "SYN-CHECK", "equipment_class": "generator_diesel", "quantity": 1},
        "quote_ref": {"document_id": DOC_A},
        "accept_default_milestones": True,
    }
    today = make_context(cq_task).clock.today().isoformat()
    cq_text = f"Delivery in 12 weeks ARO.\nValid until: {today}\nQuantity: 1\nTerms: DAP"

    cq_rec = RecordingTransport(_scripted_server_for_case("Delivery in 12 weeks ARO.").transport())
    cq_ctx = _build_ctx(cq_task, "lead_time.check_quote", "agentic", cq_text, cq_rec)
    cq_env = await spec.run(cq_ctx.tool, cq_ctx.request, cq_ctx)
    assert cq_env.findings, cq_env
    cq_rec.save(FIXTURES / "agentic_check_quote.json", specialist="lead_time", name="check_quote")

    b_rec = RecordingTransport(_scripted_server_for_case("Delivery in 12 weeks ARO.").transport())
    b_ctx = _build_ctx(cq_task, "lead_time.check_quote", "agentic", cq_text, b_rec, tools_cap=1)
    await spec.run(b_ctx.tool, b_ctx.request, b_ctx)
    b_rec.save(
        FIXTURES / "agentic_check_quote_budget.json",
        specialist="lead_time",
        name="check_quote_budget",
    )


if __name__ == "__main__" and sys.argv[1:] == ["--record"]:
    asyncio.run(_record())
