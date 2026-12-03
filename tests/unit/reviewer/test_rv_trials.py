"""The second trial (DOC3-RC §P.3.5, RC-17; §P.11 `trials.py`): exactly one `ctx.llm.chat` call,
no tools, spans in a shuffled order reproducible per seed, charged one tool call, and no third
trial."""

from __future__ import annotations

import inspect
import json
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, cast

import pytest

from amber.core.llm import LLMGateway
from amber.core.specialist import RunContext
from amber.specialists.reviewer import ids, trials
from amber.specialists.reviewer.config import ReviewerConfig
from amber.specialists.reviewer.domain.spans import shuffle_spans
from amber.specialists.reviewer.models import ItemSession, ReviewItem, Span
from amber.specialists.reviewer.trials import second_trial, trial_seed
from tests.integration.reviewer.rv_model_harness import EvidenceFindings, make_ctx
from tests.unit.reviewer.rv_helpers import view

RUBRIC = ReviewerConfig.load().rubric
TARGET = "F-SYNRVT000000000000000000001"


@dataclass
class _Runtime:
    location: str = "CLOUD"


@dataclass
class _Result:
    parsed: dict[str, Any]
    text: str = ""
    tokens_in: int = 10
    tokens_out: int = 5
    cost_estimate: Decimal | None = None


@dataclass
class CountingLLM:
    """Answers every chat with the scripted flat answer and records each call."""

    answer: dict[str, Any]
    calls: list[dict[str, Any]] = field(default_factory=lambda: [])

    def runtime(self, role: Any) -> _Runtime:
        return _Runtime()

    async def chat(
        self, role: Any, messages: Any, tools: Any = None, response_schema: Any = None, **kw: Any
    ) -> _Result:
        self.calls.append({"role": role, "messages": messages, "tools": tools, **kw})
        return _Result(parsed=dict(self.answer))


def _spans(n: int = 5) -> list[Span]:
    return [
        Span(
            evidence_id=f"E-{i}",
            document_id="D-SYN-RV-SPEC",
            document_version_hash="sha",
            page=i,
            quote=f"quote number {i}",
            finding_id=TARGET,
        )
        for i in range(1, n + 1)
    ]


def _session() -> ItemSession:
    item = ReviewItem(
        item_id=f"{TARGET}:source_support",
        check_kind="source_support",
        targets=[view(TARGET, "spec_submittal_compliance", "verdict")],
        spans=_spans(),
    )
    return ItemSession(item=item)


def _ctx(llm: CountingLLM) -> RunContext:
    return make_ctx(
        EvidenceFindings(),
        {"target_finding_ids": [TARGET]},
        tool=ids.REVIEW_FINDINGS,
        mode="pipeline",
        llm=cast(LLMGateway, llm),
    )


def _answer(**overrides: str) -> dict[str, Any]:
    flat = {"a_" + i.replace("-", "_"): "TRUE" for i, _ in RUBRIC.statements_for("source_support")}
    return flat | overrides | {"evidence_ids": ["E-2"], "rationale": "The span states it."}


@pytest.mark.asyncio
async def test_exactly_one_chat_call_with_no_tools() -> None:
    llm = CountingLLM(_answer(a_R_SS_1="FALSE"))
    ctx = _ctx(llm)
    trial = await second_trial(_session(), RUBRIC, ctx)
    assert len(llm.calls) == 1
    (call,) = llm.calls
    assert call["tools"] is None
    assert call["purpose"] == "reviewer.trial2"
    assert "rv_core@v1#" in call["prompt_version"]
    assert (trial.verdict, trial.rubric_item) == ("not_supported", "R-SS-1")
    assert trial.evidence_ids == ["E-2"]
    assert ctx.budget.used().tools == 1  # counts against the item's tool cap
    assert ctx.budget.used().tokens == 15


@pytest.mark.asyncio
async def test_no_third_trial_even_when_trials_disagree() -> None:
    """A negative second trial is returned as is: trials.py never asks again or decides."""
    llm = CountingLLM(_answer(a_R_SS_2="FALSE"))
    trial = await second_trial(_session(), RUBRIC, _ctx(llm))
    assert trial.verdict == "partial"
    assert len(llm.calls) == 1
    body = inspect.getsource(trials.second_trial)
    assert body.count("await ") == 1  # one model call, nothing that could ask again


@pytest.mark.asyncio
async def test_spans_are_shown_in_the_seeded_shuffled_order() -> None:
    llm = CountingLLM(_answer())
    ctx = _ctx(llm)
    session = _session()
    await second_trial(session, RUBRIC, ctx)
    user = llm.calls[0]["messages"][1]["content"]
    shown = [
        line.split()[1].removeprefix("id=")
        for line in user.splitlines()
        if line.startswith("<<SPAN")
    ]
    seed = trial_seed(ctx.request.correlation_id, session.item.item_id)
    assert shown == [s.evidence_id for s in shuffle_spans(session.item.spans, seed)]
    assert "STATEMENTS" in llm.calls[0]["messages"][0]["content"] or "R-SS-1" in user


def test_shuffled_seed_reproducible() -> None:
    spans = _spans(8)
    a, b = shuffle_spans(spans, "seed-1"), shuffle_spans(spans, "seed-1")
    assert [s.evidence_id for s in a] == [s.evidence_id for s in b]
    assert sorted(s.evidence_id for s in a) == sorted(s.evidence_id for s in spans)
    orders = {tuple(s.evidence_id for s in shuffle_spans(spans, f"seed-{i}")) for i in range(6)}
    assert len(orders) > 1
    assert trial_seed("COR-1", "I-1") == trial_seed("COR-1", "I-1") != trial_seed("COR-1", "I-2")


@pytest.mark.asyncio
async def test_format_failure_returns_no_verdict() -> None:
    from amber.core.llm import SchemaInvalid

    class Failing(CountingLLM):
        async def chat(self, *a: Any, **kw: Any) -> _Result:
            self.calls.append(kw)
            raise SchemaInvalid("bad", role="reviewer")

    llm = Failing({})
    trial = await second_trial(_session(), RUBRIC, _ctx(llm))
    assert trial.verdict is None
    assert len(llm.calls) == 1
    assert json.dumps(trial.answers) == "{}"
