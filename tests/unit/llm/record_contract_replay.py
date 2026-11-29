"""Record `fixtures/llm/gateway/contract_chat.json` from the fake OpenAI-compatible server.

Run: `uv run python -m tests.unit.llm.record_contract_replay`. Replays are recorded, never
hand-written (fixtures/AGENTS.md); this is the recorder for the gateway's own contract replay.
Specialist replays use the same `RecordingTransport` against a real model in their agentic steps.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx

from amber.core.llm import ChatResult, LLMGateway, RecordingTransport
from amber.core.llm.egress_stub import StubEgressGuard, stub_http_client_factory
from tests.unit.llm.fake_openai import FakeOpenAIServer, Reply
from tests.unit.llm.helpers import ENV, FakeCtx, counter_ids, fixed_clock, standard_models

FIXTURE = (
    Path(__file__).resolve().parents[3] / "fixtures" / "llm" / "gateway" / "contract_chat.json"
)

MESSAGES = [
    {"role": "system", "content": "Extract the door fire rating as JSON."},
    {"role": "user", "content": "Door D1: 90 minute fire rating, label required."},
]
SCHEMA = {
    "type": "object",
    "properties": {"door": {"type": "string"}, "minutes": {"type": "integer", "minimum": 0}},
    "required": ["door", "minutes"],
    "additionalProperties": False,
}


def scripted_server() -> FakeOpenAIServer:
    return FakeOpenAIServer().script(
        Reply(content='{"door": "D1", "minutes": 90}', prompt_tokens=42, completion_tokens=9)
    )


def gateway_over(transport: httpx.AsyncBaseTransport) -> LLMGateway:
    return LLMGateway(
        standard_models(),
        "cloud",
        get_http_client=stub_http_client_factory(StubEgressGuard(), transport),
        environ=ENV,
        clock=fixed_clock(),
        new_id=counter_ids(),
    )


async def run_scenario(gateway: LLMGateway) -> ChatResult:
    return await gateway.chat(
        "strong", MESSAGES, response_schema=SCHEMA, ctx=FakeCtx(), prompt_version="contract-1"
    )


async def record(path: Path = FIXTURE) -> ChatResult:
    recorder = RecordingTransport(scripted_server().transport())
    result = await run_scenario(gateway_over(recorder))
    recorder.save(path, specialist="gateway", name="contract_chat")
    return result


if __name__ == "__main__":
    print(asyncio.run(record()).model_dump_json(indent=2))
