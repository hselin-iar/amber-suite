"""AgentLoop on the toy specialist, from recorded replays (DOC4 A7 done-when; DOC3-overall §3.6).

Named tests: recorded-replay loop, budget exhaustion (`partial` with open items), pause/resume with
no repeated steps, pipeline/agentic parity (schema-identical envelopes), located repair (two
repairs then abstain), and a tool call whose argument is document text is refused.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from typing import Any

import pytest

from amber.core.agent.loop import CHECKPOINTS, forget_run, pause_run, resume_run, run_control
from amber.core.contract.envelope import Envelope
from amber.core.contract.events import RunEvent
from amber.core.contract.registries import ErrorCode, OpenItemReason
from amber.core.llm.local_safe import lint
from amber.core.verifier.v5 import clear_v5_hook
from tests.fakes import FakeEventSink
from tests.integration.toy.replays import (
    EV_A,
    FIXTURES,
    QUOTE,
    gateway_over,
    replay_gateway,
)
from tests.integration.toy.toy import (
    DOC_A,
    SCOPE_A,
    SCOPE_B,
    TOY_TOOL,
    Harness,
    ToySpecialist,
    UnitToySpecialist,
    make_context,
)
from tests.unit.llm.fake_openai import FakeOpenAIServer, Reply

RUN_ID = "RUN-TOY"


@pytest.fixture(autouse=True)
def _clean() -> Iterator[None]:
    CHECKPOINTS.data.clear()
    forget_run(RUN_ID)
    clear_v5_hook()
    yield
    CHECKPOINTS.data.clear()
    forget_run(RUN_ID)
    clear_v5_hook()


def agentic(name: str, **kw: Any) -> tuple[Harness, Any]:
    gateway, replay = replay_gateway(name)
    return make_context({"label": "x"}, mode="agentic", llm=gateway, **kw), replay


def run(specialist: Any, h: Harness) -> Envelope:
    return asyncio.run(specialist.run(TOY_TOOL, h.ctx.request, h.ctx))


def events(h: Harness, kind: str) -> list[RunEvent]:
    return [e for e in h.sink.events if e.kind == kind]


def checks(env: Envelope, check_id: str) -> dict[str, str]:
    return {c.location or "": c.message or "" for c in env.checks_run if c.check_id == check_id}


# --- recorded-replay loop -------------------------------------------------------------------------


def test_recorded_replay_loop_runs_both_passes_and_drops_claims_without_evidence() -> None:
    h, replay = agentic("loop_complete")
    env = run(ToySpecialist(), h)

    assert env.status == "complete", env.errors
    assert env.run.mode == "agentic"
    (finding,) = env.findings
    assert finding.values[0].value == QUOTE
    assert finding.evidence_ids == [EV_A]
    assert env.evidence[0].verified is True
    # pass 2 claims without evidence, or citing an id pass 1 never collected, are dropped
    dropped = checks(env, "AGENT_CLAIM")
    assert set(dropped) == {"c2", "c3"}
    assert "cites no evidence" in dropped["c2"]
    assert "not collected in pass 1" in dropped["c3"]
    # every recorded exchange was used, in order, and nothing more was asked
    assert replay.remaining == 0
    # the model chose the calls; the ToySet ran them
    assert [e.payload["tool"] for e in events(h, "tool.call")] == [
        "list_documents",
        "read_page",
        "cite",
    ]
    assert len(events(h, "llm.started")) == len(events(h, "llm.call")) == 5
    # every model and tool call is logged with the run's span and node
    for kind in ("llm.started", "llm.call", "tool.started", "tool.call"):
        for e in events(h, kind):
            assert e.span_id == "SP-1"
            assert e.node_id == "N-toy"
    assert "agent_pass1@v1#" in env.run.prompt_version
    assert "agent_pass2@v1#" in env.run.prompt_version
    assert env.run.budget_used["tools"] == 3
    assert env.run.budget_used["tokens"] == 5 * 18
    Envelope.model_validate(env.model_dump(mode="json"))


# --- budget exhaustion ----------------------------------------------------------------------------


def test_budget_exhaustion_is_partial_with_the_unfinished_work_in_open_items() -> None:
    h, replay = agentic("loop_budget", max_parallel_units=1)
    env = run(UnitToySpecialist({SCOPE_A: 4, SCOPE_B: 1}), h)

    assert env.status == "partial"
    # the sibling unit finished and its finding is released
    assert [f.values[0].value for f in env.findings] == [QUOTE]
    # the exhausted unit's unfinished work is an open item, never an error status
    (item,) = env.open_items
    assert item.reason_code == OpenItemReason.EVIDENCE_INSUFFICIENT
    assert SCOPE_B in item.needed
    assert "pass1" in item.needed
    assert "pass2" in item.needed
    assert item.blocking is False
    assert [e.code for e in env.errors] == [ErrorCode.BUDGET_EXHAUSTED]
    assert replay.remaining == 0
    unit_b_calls = [e for e in events(h, "tool.call") if e.payload["tool"] == "list_documents"]
    assert len(unit_b_calls) == 2  # one per unit; S-B could afford nothing more


def test_budget_exhaustion_with_nothing_verified_is_abstained_not_error() -> None:
    server = FakeOpenAIServer().script(
        Reply(tool_calls=(("tc1", "list_documents", "{}"),), finish_reason="tool_calls")
    )
    h = make_context({"label": "x"}, mode="agentic", llm=gateway_over(server.transport(), "cloud"))
    env = run(UnitToySpecialist({SCOPE_A: 1}), h)

    assert env.status == "abstained"
    assert env.findings == []
    assert [i.reason_code for i in env.open_items] == [OpenItemReason.EVIDENCE_INSUFFICIENT]
    assert [e.code for e in env.errors] == [ErrorCode.BUDGET_EXHAUSTED]
    assert len(server.requests) == 1


# --- pause / resume -------------------------------------------------------------------------------


class PauseAfter(FakeEventSink):
    """Requests `pause_run` when a given tool call is logged (as the coordinator would)."""

    def __init__(self, tool: str) -> None:
        super().__init__()
        self.tool = tool

    def append(self, event: RunEvent) -> None:
        super().append(event)
        if event.kind == "tool.call" and event.payload["tool"] == self.tool:
            pause_run(event.run_id)


async def _until_paused() -> None:
    # Wall-clock bound, not a count of loop turns: on a loaded CI runner the unit can need more
    # turns than any fixed count (the test failed once with 200).
    deadline = asyncio.get_running_loop().time() + 10.0
    while asyncio.get_running_loop().time() < deadline:
        if run_control(RUN_ID).waiting:
            return
        await asyncio.sleep(0.002)
    raise AssertionError("the unit never paused")


def _step_names(sink: FakeEventSink) -> list[str]:
    return [e.payload["step_name"] for e in sink.events if e.kind == "step.started"]


def test_pause_finishes_the_step_checkpoints_and_resumes_with_no_repeated_step() -> None:
    gateway, replay = replay_gateway("loop_parity")
    sink = PauseAfter("read_page")
    h = make_context({"label": "x"}, mode="agentic", llm=gateway, sink=sink)

    async def scenario() -> Envelope:
        task = asyncio.create_task(ToySpecialist().run(TOY_TOOL, h.ctx.request, h.ctx))
        await _until_paused()
        # the step in flight finished (read_page logged and its step closed), then a checkpoint
        assert _step_names(sink)[-1].endswith(".read_page")
        assert sink.events[-1].kind == "step.finished"
        assert CHECKPOINTS.keys()
        frozen = len(sink.events)
        for _ in range(20):
            await asyncio.sleep(0)
        assert len(sink.events) == frozen  # nothing runs while paused
        resume_run(RUN_ID)
        return await task

    env = asyncio.run(scenario())
    assert env.status == "complete", env.errors
    assert [f.values[0].value for f in env.findings] == [QUOTE]
    names = _step_names(sink)
    assert len(names) == len(set(names))
    assert [e.payload["tool"] for e in events(h, "tool.call")] == [
        "list_documents",
        "read_page",
        "cite",
    ]
    assert replay.remaining == 0
    assert CHECKPOINTS.keys() == []  # a finished unit leaves no checkpoint


def test_a_restarted_run_resumes_from_the_checkpoint_with_no_repeated_step() -> None:
    gateway, replay = replay_gateway("loop_parity")
    first = PauseAfter("read_page")
    h1 = make_context({"label": "x"}, mode="agentic", llm=gateway, sink=first)

    async def interrupted() -> None:
        task = asyncio.create_task(ToySpecialist().run(TOY_TOOL, h1.ctx.request, h1.ctx))
        await _until_paused()
        task.cancel()  # the process stops while paused
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(interrupted())
    assert len(CHECKPOINTS.keys()) == 1
    resume_run(RUN_ID)

    # a new process: fresh context, budget and event sink; same run, same recorded model
    second = FakeEventSink()
    h2 = make_context({"label": "x"}, mode="agentic", llm=gateway, sink=second)
    env = run(ToySpecialist(), h2)

    assert env.status == "complete", env.errors
    assert [f.values[0].value for f in env.findings] == [QUOTE]
    assert [e.payload["tool"] for e in events(h2, "tool.call")] == ["cite"]
    before, after = _step_names(first), _step_names(second)
    assert not set(before) & set(after), "a step ran twice"
    assert replay.remaining == 0
    assert env.run.budget_used["tools"] == 3  # the spend before the restart carried over


# --- parity (bet B) -------------------------------------------------------------------------------

RUN_SPECIFIC = {"mode", "budget_used", "prompt_version", "duration_ms", "cost_estimate"}


def _shape(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _shape(v) for k, v in sorted(value.items())}  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
    if isinstance(value, list):
        return ["list", *sorted({json.dumps(_shape(v), sort_keys=True) for v in value})]  # pyright: ignore[reportUnknownVariableType]
    return type(value).__name__


def _diff(a: Any, b: Any, path: str = "$") -> list[str]:
    if isinstance(a, dict) and isinstance(b, dict):
        out: list[str] = []
        for key in sorted(set(a) | set(b)):  # pyright: ignore[reportUnknownArgumentType, reportUnknownVariableType]
            if key not in a or key not in b:
                out.append(f"{path}.{key}: only in {'pipeline' if key in a else 'agentic'}")
            else:
                out.extend(_diff(a[key], b[key], f"{path}.{key}"))
        return out
    if "NoneType" in (a, b) and isinstance(a, str) and isinstance(b, str):
        return []  # a nullable field with a value on one side only: the same schema
    return [] if a == b else [f"{path}: {a!r} != {b!r}"]


def test_parity_pipeline_and_agentic_envelopes_are_schema_identical() -> None:
    pipeline = run(ToySpecialist(), make_context({"label": "x"}))
    h, replay = agentic("loop_parity")
    agent = run(ToySpecialist(), h)
    assert replay.remaining == 0

    p, a = pipeline.model_dump(mode="json"), agent.model_dump(mode="json")
    Envelope.model_validate(p)
    Envelope.model_validate(a)
    # schema-identical: the same fields and types everywhere
    assert _diff(_shape(p), _shape(a)) == []
    # and the same content, apart from how the run was orchestrated
    for env in (p, a):
        for key in RUN_SPECIFIC:
            env["run"].pop(key)
    assert _diff(p, a) == []
    assert (pipeline.run.mode, agent.run.mode) == ("pipeline", "agentic")


# --- located repair -------------------------------------------------------------------------------


def test_located_repair_twice_then_abstain_for_that_claim() -> None:
    h, replay = agentic("loop_repair")
    env = run(ToySpecialist(), h)

    assert env.status == "complete", env.errors
    # c2 verified first time and is released; c1 never matched its quote
    assert [f.values[0].value for f in env.findings] == ["480 V"]
    abstained = checks(env, "AGENT_CLAIM")
    assert set(abstained) == {"c1"}
    assert "abstained" in abstained["c1"]
    assert "2 repairs" in abstained["c1"]
    # verifier results for c1: the original claim and its two repairs, then nothing more
    attempts = [
        e.payload["repair_attempt"]
        for e in events(h, "verifier.result")
        if e.payload["claim_id"] == "c1"
    ]
    assert attempts == [0, 1, 2]
    assert replay.remaining == 0  # exactly two repair calls were made
    # the repair message is located: the check, what the quote says, and where
    body = json.loads((FIXTURES / "loop_repair.json").read_text())
    repair_turn = body["interactions"][5]["request"]["body"]["messages"][-1]["content"]
    assert "V3 failed: quote says 'rated 480 V', claim says 'rated 600 V'" in repair_turn
    assert f"at {DOC_A} p.1" in repair_turn


# --- tool targets ---------------------------------------------------------------------------------


def test_a_tool_call_whose_argument_is_document_text_is_rejected() -> None:
    h, replay = agentic("loop_text_target")
    env = run(ToySpecialist(), h)

    assert env.status == "complete"
    assert env.findings == []
    assert events(h, "tool.call") == []  # the tool never ran
    (why,) = checks(env, "AGENT_TOOL_TARGET").values()
    assert "Switchgear rated 480 V" in why
    assert "never document text" in why
    assert env.run.budget_used["tools"] == 1  # a refused call still costs its turn
    assert replay.remaining == 0
    # the refusal is what the model observed
    body = json.loads((FIXTURES / "loop_text_target.json").read_text())
    observed = body["interactions"][1]["request"]["body"]["messages"][-1]
    assert observed["role"] == "tool"
    assert "not an id from this run" in observed["content"]


# --- V5 and LOCAL aliases -------------------------------------------------------------------------


def test_only_judgment_claims_reach_the_checker_v5_hook() -> None:
    h, replay = agentic("loop_judgment")
    env = run(ToySpecialist(), h)

    assert env.status == "complete", env.errors
    # c1 (extraction) is released; c2 (judgment) passed V1-V4 but the checker did not support it
    assert len(env.findings) == 1
    v5 = checks(env, "V5")
    assert set(v5) == {"c2"}
    assert "does not support" in v5["c2"]
    assert "abstained" in checks(env, "AGENT_CLAIM")["c2"]
    body = json.loads((FIXTURES / "loop_judgment.json").read_text())
    check_calls = [i for i in body["interactions"] if i["request"]["path"].endswith("/v1/check")]
    assert len(check_calls) == 1
    assert check_calls[0]["request"]["body"]["evidence_text"] == QUOTE
    assert replay.remaining == 0


def test_a_local_alias_gets_local_safe_tool_schemas_and_two_step_claims() -> None:
    h, replay = agentic("loop_local")
    env = run(ToySpecialist(), h)

    assert env.status == "complete", env.errors
    assert [f.values[0].value for f in env.findings] == [QUOTE]
    assert replay.remaining == 0
    body = json.loads((FIXTURES / "loop_local.json").read_text())
    requests = [i["request"]["body"] for i in body["interactions"]]
    for tool in requests[0]["tools"]:
        assert lint(tool["function"]["parameters"]) == []
    # pass 2 is extract (no schema) then format (local-safe schema)
    assert "response_format" not in requests[-2]
    assert requests[-1]["response_format"]["type"] == "json_schema"
    two_step = [e for e in events(h, "llm.call") if e.payload["location"] == "LOCAL"]
    assert len(two_step) == 6
