"""Adapter contract test against a fake OpenAI-compatible server (DOC3-overall §3.7, DOC4 A5)."""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal

import httpx
import pytest

from amber.core.contract.events import LlmCallPayload, LlmStartedPayload
from amber.core.contract.registries import ErrorCode
from amber.core.llm import (
    EgressDenied,
    ModelEntry,
    ModelUnavailable,
    QuotaExceeded,
    StubEgressGuard,
)
from amber.core.llm.egress_stub import EgressBlocked, call_context, stub_http_client_factory
from amber.core.llm.openai_compat import OpenAICompatAdapter
from amber.core.llm.quota import watch_quota
from tests.unit.llm.fake_openai import FakeOpenAIServer, Reply
from tests.unit.llm.helpers import ENV, FakeCtx, cloud, make_gateway, standard_models

pytestmark = pytest.mark.asyncio

MESSAGES = [{"role": "system", "content": "Be terse."}, {"role": "user", "content": "Hello"}]


def _entry() -> ModelEntry:
    return ModelEntry.model_validate(cloud("strong") | {"alias": "strong"})


def _adapter(server: FakeOpenAIServer, guard: StubEgressGuard | None = None) -> OpenAICompatAdapter:
    factory = stub_http_client_factory(guard or StubEgressGuard(), server.transport())
    return OpenAICompatAdapter(factory, environ=ENV)


async def _complete(adapter: OpenAICompatAdapter, **kw: object):
    with call_context(
        run_id="run-1",
        request_id="req-1",
        correlation_id="corr-1",
        project_id="proj-1",
        scope_id="scope-a",
        caller="compliance",
        channel="core.llm",
        call_kind="model",
        purpose="llm.chat",
    ):
        return await adapter.complete(_entry(), messages=MESSAGES, **kw)  # type: ignore[arg-type]


async def test_plain_chat_matches_the_wire_contract() -> None:
    server = FakeOpenAIServer().script(Reply(content="Hi.", prompt_tokens=5, completion_tokens=2))
    completion = await _complete(_adapter(server))

    assert server.hosts == ["api.alpha.example:443"]
    sent = server.requests[0]
    assert sent["model"] == "alpha-strong-1"
    assert sent["messages"] == MESSAGES
    assert "response_format" not in sent
    assert "tools" not in sent
    assert completion.text == "Hi."
    assert (completion.tokens_in, completion.tokens_out) == (5, 2)
    assert completion.finish_reason == "stop"
    assert completion.model_id == "alpha-strong-1"


async def test_tools_and_response_format_are_sent_and_tool_calls_parsed() -> None:
    server = FakeOpenAIServer().script(
        Reply(
            content=None,
            tool_calls=(("t1", "read_page", '{"page": 3}'),),
            finish_reason="tool_calls",
        )
    )
    tools = [
        {
            "type": "function",
            "function": {
                "name": "read_page",
                "parameters": {"type": "object", "properties": {"page": {"type": "integer"}}},
            },
        }
    ]
    fmt = {"type": "json_schema", "json_schema": {"name": "x", "schema": {"type": "object"}}}
    completion = await _complete(_adapter(server), tools=tools, response_format=fmt)

    assert server.requests[0]["tools"] == tools
    assert server.requests[0]["response_format"] == fmt
    (call,) = completion.tool_calls
    assert (call.id, call.name, call.arguments) == ("t1", "read_page", {"page": 3})


async def test_reasoning_text_is_kept_apart_from_content() -> None:
    server = FakeOpenAIServer().script(Reply(content='{"a": 1}', reasoning_content="thinking..."))
    completion = await _complete(_adapter(server))
    assert completion.text == '{"a": 1}'
    assert completion.reasoning_text == "thinking..."


async def test_leading_thought_block_is_stripped_into_reasoning_text() -> None:
    server = FakeOpenAIServer().script(
        Reply(content='<thought>step 1\nstep 2</thought>\n{"ok": true}')
    )
    completion = await _complete(_adapter(server))
    assert completion.text == '{"ok": true}'
    assert completion.reasoning_text == "step 1\nstep 2"


async def test_unclosed_thought_block_stays_in_content() -> None:
    raw = "<thought>unfinished"
    server = FakeOpenAIServer().script(Reply(content=raw))
    completion = await _complete(_adapter(server))
    assert completion.text == raw
    assert completion.reasoning_text is None


async def test_tool_call_extra_content_is_captured() -> None:
    sig = {"google": {"thought_signature": "sig-abc"}}
    server = FakeOpenAIServer().script(
        Reply(
            tool_calls=(("t1", "read_page", '{"page": 1}'),),
            tool_call_extra=(sig,),
            finish_reason="tool_calls",
        )
    )
    (call,) = (await _complete(_adapter(server))).tool_calls
    assert call.extra_content == sig


async def test_invalid_tool_arguments_are_kept_raw() -> None:
    server = FakeOpenAIServer().script(Reply(tool_calls=(("t1", "f", "{not json"),)))
    (call,) = (await _complete(_adapter(server))).tool_calls
    assert call.arguments is None
    assert call.arguments_json == "{not json"


@pytest.mark.parametrize(("status", "retryable"), [(503, True), (429, True), (401, False)])
async def test_http_errors_map_to_model_unavailable(status: int, retryable: bool) -> None:
    server = FakeOpenAIServer().script(Reply(status=status))
    with pytest.raises(ModelUnavailable) as info:
        await _complete(_adapter(server))
    assert info.value.code is ErrorCode.MODEL_UNAVAILABLE
    assert info.value.retryable is retryable


async def test_http_429_is_a_quota_pause_with_its_retry_after() -> None:
    server = FakeOpenAIServer().script(Reply(status=429, headers=(("Retry-After", "3600"),)))
    with pytest.raises(QuotaExceeded) as info:
        await _complete(_adapter(server))
    assert isinstance(info.value, ModelUnavailable)  # same code, same handling in specialists
    assert info.value.code is ErrorCode.MODEL_UNAVAILABLE
    assert info.value.retryable is True
    assert info.value.retry_after_s == 3600.0


@pytest.mark.parametrize("header", [None, "soon", "-5"])
async def test_http_429_without_a_usable_retry_after_has_none(header: str | None) -> None:
    headers = (("Retry-After", header),) if header is not None else ()
    server = FakeOpenAIServer().script(Reply(status=429, headers=headers))
    with pytest.raises(QuotaExceeded) as info:
        await _complete(_adapter(server))
    assert info.value.retry_after_s is None


@pytest.mark.parametrize("status", [401, 500, 503])
async def test_other_http_errors_are_not_a_quota_pause(status: int) -> None:
    server = FakeOpenAIServer().script(Reply(status=status))
    with pytest.raises(ModelUnavailable) as info:
        await _complete(_adapter(server))
    assert not isinstance(info.value, QuotaExceeded)


async def test_a_429_is_recorded_for_the_active_quota_watch_only() -> None:
    server = FakeOpenAIServer().script(Reply(status=429), Reply(status=429))
    with watch_quota() as hits, pytest.raises(QuotaExceeded):
        await _complete(_adapter(server))
    assert [h.retryable for h in hits] == [True]
    with pytest.raises(QuotaExceeded):  # no watch active: nothing is recorded, nothing breaks
        await _complete(_adapter(server))


async def test_connection_refused_maps_to_model_unavailable() -> None:
    server = FakeOpenAIServer(down_hosts={"api.alpha.example:443"})
    with pytest.raises(ModelUnavailable):
        await _complete(_adapter(server))


async def test_missing_byok_key_fails_before_any_request() -> None:
    server = FakeOpenAIServer()
    factory = stub_http_client_factory(StubEgressGuard(), server.transport())
    with pytest.raises(ModelUnavailable, match="AMBER_ALPHA_KEY"):
        await OpenAICompatAdapter(factory, environ={}).complete(_entry(), messages=MESSAGES)
    assert server.hosts == []


async def test_egress_block_maps_to_egress_denied_and_never_reaches_the_server() -> None:
    server = FakeOpenAIServer()
    guard = StubEgressGuard(deny=lambda intent: intent.destination.startswith("api.alpha"))
    with pytest.raises(EgressDenied) as info:
        await _complete(_adapter(server, guard))
    assert info.value.code is ErrorCode.EGRESS_DENIED
    assert server.hosts == []


async def test_a_request_without_call_context_is_blocked() -> None:
    server = FakeOpenAIServer()
    guard = StubEgressGuard()
    client = stub_http_client_factory(guard, server.transport())("compliance", "llm.chat")
    async with client:
        with pytest.raises(EgressBlocked) as info:
            await client.post("https://api.alpha.example/v1/chat/completions", json={})
    assert info.value.reason_code == "NO_CALL_CONTEXT"
    assert server.hosts == []


async def test_gateway_chat_checks_egress_per_request_and_records_llm_call() -> None:
    server = FakeOpenAIServer().script(
        Reply(content="Hi.", prompt_tokens=1000, completion_tokens=500)
    )
    gateway, guard = make_gateway(standard_models(), "cloud", server)
    ctx = FakeCtx()

    result = await gateway.chat("strong", MESSAGES, ctx=ctx, prompt_version="p-1")

    (intent,) = guard.intents
    body = json.dumps(server.requests[0]).encode()
    assert intent.caller == "compliance"
    assert intent.channel == "core.llm"
    assert intent.call_kind == "model"
    assert intent.purpose == "llm.chat"
    assert intent.destination == "api.alpha.example:443"
    assert intent.model_id == "alpha-strong-1"
    assert intent.role_alias == "strong"
    assert intent.run_id == "run-1"
    assert intent.payload_bytes > 0
    assert intent.payload_hash.startswith("sha256:")
    assert json.loads(body) == server.requests[0]

    assert ctx.events.kinds() == ["llm.started", "llm.call"]
    started: LlmStartedPayload = ctx.events.payloads("llm.started")[0]
    call: LlmCallPayload = ctx.events.payloads("llm.call")[0]
    assert started.call_id == call.call_id == result.call_ids[0]
    assert (call.provider, call.model_id, call.location) == (
        "byok:alpha",
        "alpha-strong-1",
        "CLOUD",
    )
    assert (call.tokens_in, call.tokens_out) == (1000, 500)
    assert call.cost_estimate == Decimal("0.006")  # 1000 * 2.00/1M + 500 * 8.00/1M
    assert call.prompt_version == "p-1"
    assert call.error_type is None
    prompt_blob, _ = ctx.blobs.stored[call.prompt_ref]
    assert json.loads(prompt_blob)["messages"] == MESSAGES
    assert call.completion_ref is not None
    assert ctx.blobs.stored[call.completion_ref][0] == b"Hi."

    assert result.text == "Hi."
    assert result.cost_estimate == Decimal("0.006")
    assert not hasattr(result, "confidence")


async def test_payload_hash_is_the_sha256_of_the_real_body() -> None:
    seen: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.content)
        return httpx.Response(200, json={})

    guard = StubEgressGuard()
    client = stub_http_client_factory(guard, httpx.MockTransport(handler))("compliance", "llm.chat")

    async with client:
        with call_context(
            run_id="r",
            request_id="q",
            correlation_id="c",
            project_id="p",
            scope_id="s",
            caller="compliance",
            channel="core.llm",
            call_kind="model",
            purpose="llm.chat",
        ):
            await client.post("http://llm:8080/v1/x", content=b"abc")
    assert guard.intents[0].payload_hash == "sha256:" + hashlib.sha256(seen[0]).hexdigest()
    assert guard.intents[0].destination == "llm:8080"
