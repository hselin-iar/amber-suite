"""Recorded replays of the toy specialist in agentic mode (DOC4 A7; fixtures/llm/toy/).

Run: `uv run python -m tests.integration.toy.replays`. Replays are recorded, never hand-written
(fixtures/AGENTS.md): each scenario runs the toy through the real shell, AgentLoop, gateway,
adapter and SDK against the scripted fake OpenAI-compatible server, and `RecordingTransport` keeps
the wire exchanges. Tests replay them with `replay_gateway`. No header (so no key) and no host is
stored; the fake server opens no socket.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx

from amber.core.contract.envelope import Envelope
from amber.core.contract.ids import evidence_id
from amber.core.llm import LLMGateway, RecordingTransport, ReplayTransport
from amber.core.llm.egress_stub import StubEgressGuard, stub_http_client_factory
from amber.core.specialist import BaseSpecialist
from tests.fakes.checker import FakeChecker
from tests.integration.toy.toy import (
    DOC_A,
    DOC_B,
    SCOPE_A,
    SCOPE_B,
    TOY_TOOL,
    ToySpecialist,
    UnitToySpecialist,
    make_context,
)
from tests.unit.llm.fake_openai import FakeOpenAIServer, Reply
from tests.unit.llm.helpers import ENV, counter_ids, fixed_clock, routed, standard_models

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "llm" / "toy"

QUOTE = "rated 480 V"
EV_A = evidence_id([DOC_A, 1, QUOTE])
EV_B = evidence_id([DOC_B, 1, QUOTE])


def _call(cid: str, name: str, args: dict[str, object]) -> Reply:
    return Reply(tool_calls=((cid, name, json.dumps(args)),), finish_reason="tool_calls")


def _claims(*claims: dict[str, object]) -> Reply:
    return Reply(content=json.dumps({"claims": list(claims)}))


def _claim(
    claim_id: str, value: str | None, evidence_ids: list[str], kind: str = "extraction"
) -> dict[str, object]:
    return {
        "claim_id": claim_id,
        "statement": "The document states the rating.",
        "field": "rating",
        "value": value,
        "kind": kind,
        "evidence_ids": evidence_ids,
    }


def _pass1(doc: str, cite: bool = True) -> list[Reply]:
    replies = [
        _call("tc1", "list_documents", {}),
        _call("tc2", "read_page", {"document_id": doc, "page": 1}),
    ]
    if cite:
        replies.append(
            _call(
                "tc3",
                "cite",
                {"document_id": doc, "locator": {"page": 1, "bbox": None}, "quote": QUOTE},
            )
        )
    replies.append(Reply(content="Evidence collected."))
    return replies


@dataclass(frozen=True)
class Scenario:
    name: str
    profile: str
    replies: list[Reply]
    specialist: Callable[[], BaseSpecialist]
    max_parallel_units: int = 4
    checker: bool = False
    """Route `/v1/check` to the fake checker service (the default V5 path, `ctx.llm.check`)."""


SCENARIOS: dict[str, Scenario] = {
    s.name: s
    for s in (
        # pass 1 lists, reads and cites; pass 2 makes one good claim, one without evidence and
        # one citing an id pass 1 never collected (both dropped by code)
        Scenario(
            "loop_complete",
            "cloud",
            [
                *_pass1(DOC_A),
                _claims(
                    _claim("c1", QUOTE, [EV_A]),
                    _claim("c2", QUOTE, []),
                    _claim("c3", QUOTE, ["EV-NOT-COLLECTED"]),
                ),
            ],
            ToySpecialist,
        ),
        # the same calls as the pipeline, one claim: the parity run (bet B)
        Scenario(
            "loop_parity",
            "cloud",
            [*_pass1(DOC_A), _claims(_claim("c1", QUOTE, [EV_A]))],
            ToySpecialist,
        ),
        # an extraction claim and a judgment claim on the same evidence (V5 sees only c2)
        Scenario(
            "loop_judgment",
            "cloud",
            [
                *_pass1(DOC_A),
                _claims(_claim("c1", QUOTE, [EV_A]), _claim("c2", QUOTE, [EV_A], "judgment")),
            ],
            ToySpecialist,
            checker=True,
        ),
        # c1 claims 600 V against a 480 V quote and stays wrong through two repairs (abstain);
        # c2 verifies first time
        Scenario(
            "loop_repair",
            "cloud",
            [
                *_pass1(DOC_A),
                _claims(_claim("c1", "rated 600 V", [EV_A]), _claim("c2", "480 V", [EV_A])),
                Reply(content=json.dumps(_claim("c1", "rated 600 V", [EV_A]))),
                Reply(content=json.dumps(_claim("c1", "600 V", [EV_A]))),
            ],
            ToySpecialist,
        ),
        # the model passes document text as the read target: refused before the tool runs
        Scenario(
            "loop_text_target",
            "cloud",
            [
                _call("tc1", "read_page", {"document_id": "Switchgear rated 480 V", "page": 1}),
                Reply(content="Nothing to cite."),
            ],
            ToySpecialist,
        ),
        # one unit per scope, run one at a time; S-B has one tool call of budget
        Scenario(
            "loop_budget",
            "cloud",
            [
                *_pass1(DOC_A),
                _claims(_claim("c1", QUOTE, [EV_A])),
                _call("tc1", "list_documents", {}),
            ],
            lambda: UnitToySpecialist({SCOPE_A: 4, SCOPE_B: 1}),
            max_parallel_units=1,
        ),
        # the private profile: LOCAL aliases get local-safe tool schemas and two-step pass 2
        Scenario(
            "loop_local",
            "private",
            [
                *_pass1(DOC_A),
                Reply(content=f"c1: the rating is {QUOTE}, evidence {EV_A}."),
                _claims(_claim("c1", QUOTE, [EV_A])),
            ],
            ToySpecialist,
        ),
    )
}


def gateway_over(transport: httpx.AsyncBaseTransport, profile: str) -> LLMGateway:
    return LLMGateway(
        standard_models(),
        profile,
        get_http_client=stub_http_client_factory(StubEgressGuard(), transport),
        environ=ENV,
        clock=fixed_clock(),
        new_id=counter_ids(),
    )


def replay_gateway(name: str) -> tuple[LLMGateway, ReplayTransport]:
    replay = ReplayTransport.load(FIXTURES / f"{name}.json")
    return gateway_over(replay, SCENARIOS[name].profile), replay


async def run_scenario(name: str, gateway: LLMGateway) -> Envelope:
    scenario = SCENARIOS[name]
    h = make_context(
        {"label": "x"},
        mode="agentic",
        llm=gateway,
        max_parallel_units=scenario.max_parallel_units,
    )
    return await scenario.specialist().run(TOY_TOOL, h.ctx.request, h.ctx)


async def record(name: str) -> Envelope:
    scenario = SCENARIOS[name]
    server = FakeOpenAIServer().script(*scenario.replies)
    inner = routed(server, FakeChecker()) if scenario.checker else server.transport()
    recorder = RecordingTransport(inner)
    env = await run_scenario(name, gateway_over(recorder, scenario.profile))
    recorder.save(FIXTURES / f"{name}.json", specialist="toy", name=name)
    return env


def record_all() -> None:
    FIXTURES.mkdir(parents=True, exist_ok=True)
    for name in SCENARIOS:
        env = asyncio.run(record(name))
        print(f"{name}: {env.status}, {len(env.findings)} finding(s)")


if __name__ == "__main__":
    record_all()
