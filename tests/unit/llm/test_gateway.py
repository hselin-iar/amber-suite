"""LLMGateway behaviour: role resolution, reviewer family rule, check/runtime (CR-01), two-step,
repair budget, confidence never from model text, and the config loader (DOC3-overall §3.7)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from amber.core.contract.registries import ErrorCode, RoleAlias
from amber.core.llm import (
    REVIEWER_SAME_FAMILY_CHECK_ID,
    CheckOutcome,
    LLMGateway,
    ModelUnavailable,
    ResolvedModel,
    SchemaInvalid,
    load_models,
)
from amber.core.llm.local_safe import lint
from tests.fakes.checker import FakeChecker
from tests.unit.llm.fake_openai import FakeOpenAIServer, Reply
from tests.unit.llm.helpers import FakeCtx, cloud, local, make_gateway, models_file, standard_models

REPO = Path(__file__).resolve().parents[3]
MESSAGES = [{"role": "user", "content": "Door D1: 90 minute rating."}]
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"door": {"type": "string"}, "minutes": {"type": "integer", "minimum": 0}},
    "required": ["door", "minutes"],
}


# --- role resolution and runtime ----------------------------------------------------------------


def test_runtime_resolves_alias_without_exposing_config() -> None:
    gateway, _ = make_gateway(standard_models(), "cloud", FakeOpenAIServer())
    assert gateway.runtime("reviewer") == ResolvedModel(
        role=RoleAlias.REVIEWER,
        location="CLOUD",
        provider="byok:beta",
        family="beta",
        model_id="beta-reviewer-1",
        version=None,
    )
    assert gateway.runtime(RoleAlias.CHECKER).family == "t5"


def test_unknown_profile_is_rejected() -> None:
    with pytest.raises(KeyError, match="nope"):
        make_gateway(standard_models(), "nope", FakeOpenAIServer())


@pytest.mark.asyncio
async def test_alias_missing_from_profile_is_model_unavailable() -> None:
    gateway, _ = make_gateway(standard_models(), "private", FakeOpenAIServer())
    with pytest.raises(ModelUnavailable, match="vlm"):
        await gateway.chat("vlm", MESSAGES, ctx=FakeCtx())
    with pytest.raises(ModelUnavailable):
        gateway.runtime("vlm")


@pytest.mark.asyncio
async def test_placeholder_entry_is_never_called() -> None:
    models = models_file({"cloud": {"strong": cloud("strong", basis="no_public_default: pending")}})
    server = FakeOpenAIServer()
    gateway, _ = make_gateway(models, "cloud", server)
    with pytest.raises(ModelUnavailable, match="placeholder"):
        await gateway.chat("strong", MESSAGES, ctx=FakeCtx())
    assert server.hosts == []


@pytest.mark.asyncio
async def test_chat_refuses_the_checker_alias() -> None:
    gateway, _ = make_gateway(standard_models(), "cloud", FakeOpenAIServer())
    with pytest.raises(ValueError, match="check"):
        await gateway.chat("checker", MESSAGES, ctx=FakeCtx())


# --- reviewer must differ from strong in cloud (§3.7 invariant 4) -------------------------------


def test_reviewer_on_another_provider_is_not_same_family() -> None:
    gateway, _ = make_gateway(standard_models(), "cloud", FakeOpenAIServer())
    assert gateway.reviewer_same_family is False
    assert gateway.checks_run() == []


@pytest.mark.parametrize(
    "reviewer",
    [
        cloud("reviewer", "byok:alpha", "alpha"),
        cloud("reviewer", "byok:alpha", None),
    ],
    ids=["same-provider-same-family", "same-provider-unknown-family"],
)
def test_reviewer_same_provider_and_family_sets_flag_and_warning(reviewer: dict[str, Any]) -> None:
    models = models_file({"cloud": {"strong": cloud("strong"), "reviewer": reviewer}})
    gateway, _ = make_gateway(models, "cloud", FakeOpenAIServer())
    assert gateway.reviewer_same_family is True
    (check,) = gateway.checks_run()
    assert check.check_id == REVIEWER_SAME_FAMILY_CHECK_ID
    assert check.result == "fail"
    assert check.message.startswith("warning:")


def test_same_provider_but_different_family_is_allowed() -> None:
    models = models_file(
        {
            "cloud": {
                "strong": cloud("strong"),
                "reviewer": cloud("reviewer", "byok:alpha", "alpha2"),
            }
        }
    )
    gateway, _ = make_gateway(models, "cloud", FakeOpenAIServer())
    assert gateway.reviewer_same_family is False


def test_private_profile_does_not_apply_the_cloud_rule() -> None:
    gateway, _ = make_gateway(standard_models(), "private", FakeOpenAIServer())
    assert gateway.reviewer_same_family is False


# --- check (CR-DOC3-reviewer_challenger-01) ------------------------------------------------------


@pytest.mark.asyncio
async def test_check_calls_the_checker_service_through_egress() -> None:
    checker = FakeChecker()
    gateway, guard = make_gateway(standard_models(), "cloud", FakeOpenAIServer(), checker=checker)

    outcome = await gateway.check(
        "Door D1 90 minute rating", "Door D1: 90 minute rating", ctx=FakeCtx()
    )

    assert outcome == CheckOutcome(label="supported", score=1.0)
    assert checker.requests == [
        {"claim": "Door D1 90 minute rating", "evidence_text": "Door D1: 90 minute rating"}
    ]
    (intent,) = guard.intents
    assert (intent.purpose, intent.call_kind, intent.destination) == (
        "checker.check",
        "model",
        "checker:8081",
    )
    assert intent.role_alias == "checker"


@pytest.mark.asyncio
async def test_check_unsupported_claim() -> None:
    gateway, _ = make_gateway(standard_models(), "cloud", FakeOpenAIServer())
    outcome = await gateway.check(
        "Door D1 is rated 120 minute", "Door D1: 90 minute rating", ctx=FakeCtx()
    )
    assert outcome.label == "unsupported"


@pytest.mark.asyncio
async def test_check_without_a_checker_entry_is_model_unavailable() -> None:
    models = models_file({"cloud": {"strong": cloud("strong")}})
    gateway, _ = make_gateway(models, "cloud", FakeOpenAIServer())
    with pytest.raises(ModelUnavailable, match="checker"):
        await gateway.check("x", "y", ctx=FakeCtx())


# --- structured output: single step, two step, repair -------------------------------------------


@pytest.mark.asyncio
async def test_cloud_single_step_sends_the_full_schema_and_post_validates() -> None:
    server = FakeOpenAIServer().script(Reply(content='{"door": "D1", "minutes": 90}'))
    gateway, _ = make_gateway(standard_models(), "cloud", server)

    result = await gateway.chat("strong", MESSAGES, response_schema=SCHEMA, ctx=FakeCtx())

    (sent,) = server.requests
    assert sent["response_format"]["json_schema"]["schema"] == SCHEMA
    assert result.parsed == {"door": "D1", "minutes": 90}
    assert result.two_step is False
    assert result.repairs == 0


@pytest.mark.asyncio
async def test_local_defaults_to_two_step_with_a_local_safe_schema() -> None:
    server = FakeOpenAIServer().script(
        Reply(content="The door is D1 and it is rated for 90 minutes."),
        Reply(content='{"door": "D1", "minutes": 90}'),
    )
    gateway, _ = make_gateway(standard_models(), "private", server)
    nested = SCHEMA | {
        "$defs": {"N": {"type": "number", "minimum": 0}},
        "properties": SCHEMA["properties"] | {"w": {"$ref": "#/$defs/N"}},
    }
    ctx = FakeCtx()

    result = await gateway.chat("strong", MESSAGES, response_schema=nested, ctx=ctx)

    extract, fmt = server.requests
    assert "response_format" not in extract
    assert extract["messages"] == MESSAGES
    schema_sent = fmt["response_format"]["json_schema"]["schema"]
    assert lint(schema_sent) == []
    assert fmt["chat_template_kwargs"] == {"enable_thinking": False}
    assert "rated for 90 minutes" in json.dumps(fmt["messages"])
    assert result.parsed == {"door": "D1", "minutes": 90}
    assert result.two_step is True
    assert len(result.call_ids) == 2
    assert ctx.events.kinds() == ["llm.started", "llm.call", "llm.started", "llm.call"]


@pytest.mark.asyncio
async def test_one_repair_then_schema_invalid() -> None:
    server = FakeOpenAIServer().script(
        Reply(content='{"door": "D1"}'),
        Reply(content='{"door": "D1", "minutes": -5}'),
    )
    gateway, _ = make_gateway(standard_models(), "cloud", server)

    with pytest.raises(SchemaInvalid) as info:
        await gateway.chat("strong", MESSAGES, response_schema=SCHEMA, ctx=FakeCtx())

    assert info.value.code is ErrorCode.SCHEMA_INVALID
    assert len(server.requests) == 2
    repair_prompt = json.dumps(server.requests[1]["messages"])
    assert "minutes" in repair_prompt


@pytest.mark.asyncio
async def test_a_repair_that_succeeds_is_counted() -> None:
    server = FakeOpenAIServer().script(
        Reply(content="not json"), Reply(content='{"door": "D1", "minutes": 1}')
    )
    gateway, _ = make_gateway(standard_models(), "cloud", server)
    result = await gateway.chat("strong", MESSAGES, response_schema=SCHEMA, ctx=FakeCtx())
    assert result.repairs == 1
    assert result.parsed == {"door": "D1", "minutes": 1}


class Door(BaseModel):
    door: str
    minutes: int


@pytest.mark.asyncio
async def test_pydantic_response_model_is_validated_and_named() -> None:
    server = FakeOpenAIServer().script(Reply(content='{"door": "D1", "minutes": 90}'))
    gateway, _ = make_gateway(standard_models(), "cloud", server)
    ctx = FakeCtx()
    result = await gateway.chat("strong", MESSAGES, response_schema=Door, ctx=ctx)
    assert Door.model_validate(result.parsed) == Door(door="D1", minutes=90)
    assert ctx.events.payloads("llm.call")[0].response_model == "Door"


@pytest.mark.asyncio
async def test_provider_without_json_schema_gets_the_schema_in_the_messages() -> None:
    models = standard_models()
    models.capabilities["byok:alpha"] = models.capabilities["byok:alpha"].model_copy(
        update={"json_schema": False}
    )
    fenced = '```json\n{"door": "D1", "minutes": 90}\n```'
    server = FakeOpenAIServer().script(Reply(content=fenced))
    gateway, _ = make_gateway(models, "cloud", server)
    result = await gateway.chat("strong", MESSAGES, response_schema=Door, ctx=FakeCtx())
    assert (result.parsed, result.repairs) == ({"door": "D1", "minutes": 90}, 0)
    (sent,) = server.requests
    assert sent["response_format"] == {"type": "json_object"}
    assert '"minutes"' in sent["messages"][-1]["content"]


# --- confidence is never read from model text (§3.7 invariant 5) --------------------------------


@pytest.mark.asyncio
async def test_a_schema_asking_the_model_for_confidence_is_refused() -> None:
    server = FakeOpenAIServer()
    gateway, _ = make_gateway(standard_models(), "cloud", server)
    schema = {
        "type": "object",
        "properties": {"answer": {"type": "string"}, "Confidence": {"type": "number"}},
    }
    with pytest.raises(SchemaInvalid, match="confidence"):
        await gateway.chat("strong", MESSAGES, response_schema=schema, ctx=FakeCtx())
    assert server.hosts == []


@pytest.mark.asyncio
async def test_confidence_words_in_model_text_do_not_reach_the_result() -> None:
    server = FakeOpenAIServer().script(Reply(content="Confidence: 0.99. The answer is D1."))
    gateway, _ = make_gateway(standard_models(), "cloud", server)
    result = await gateway.chat("strong", MESSAGES, ctx=FakeCtx())
    assert "confidence" not in result.model_dump()
    assert result.parsed is None


# --- config loader ------------------------------------------------------------------------------


def test_every_entry_needs_a_basis() -> None:
    entry = cloud("strong")
    del entry["basis"]
    with pytest.raises(ValidationError, match="basis"):
        models_file({"cloud": {"strong": entry}})


def test_local_entry_needs_weights_hash_and_no_key() -> None:
    with pytest.raises(ValidationError, match="weights_sha256"):
        models_file({"private": {"strong": local("strong", weights_sha256=None)}})
    with pytest.raises(ValidationError, match="api_key_env"):
        models_file({"private": {"strong": local("strong", api_key_env="X")}})


def test_entry_provider_needs_a_capability_block() -> None:
    with pytest.raises(ValidationError, match="byok:gamma"):
        models_file({"cloud": {"strong": cloud("strong", "byok:gamma", "gamma")}})


def test_cost_row_needs_a_basis() -> None:
    with pytest.raises(ValidationError, match="basis"):
        models_file(
            {"cloud": {"strong": cloud("strong")}},
            costs=[
                {"model_id": "m", "currency": "USD", "input_per_mtok": "1", "output_per_mtok": "1"}
            ],
        )


def test_repo_models_yaml_loads_with_cloud_and_hybrid_blocks() -> None:
    models = load_models(REPO / "config" / "models.yaml")
    assert {"cloud", "hybrid"} <= set(models.profiles)
    assert "private" not in models.profiles  # A13's after SP10
    for profile in ("cloud", "hybrid"):
        aliases = set(models.profiles[profile])
        assert {"small", "mid", "strong", "reviewer", "vlm"} <= aliases
        assert "checker" not in aliases  # changes only through the SP10 smoke decision
        gateway = LLMGateway(models, profile)
        assert gateway.reviewer_same_family is False


@pytest.mark.asyncio
async def test_observer_sees_each_answered_call_with_its_run_and_entry() -> None:
    server = FakeOpenAIServer().script(Reply(content="a"), Reply(status=500))
    checker = FakeChecker()
    seen: list[tuple[str, str]] = []
    models = standard_models()
    gateway, _ = make_gateway(
        models,
        "cloud",
        server,
        checker=checker,
        on_use=lambda run_id, entry: seen.append((run_id, entry.alias.value)),
    )
    ctx = FakeCtx()
    await gateway.chat("small", [{"role": "user", "content": "q"}], ctx=ctx)
    with pytest.raises(ModelUnavailable):
        await gateway.chat("mid", [{"role": "user", "content": "q"}], ctx=ctx)
    assert seen == [(ctx.run_id, "small")]


@pytest.mark.asyncio
async def test_observer_sees_a_checker_call() -> None:
    seen: list[str] = []
    gateway, _ = make_gateway(
        standard_models(),
        "cloud",
        FakeOpenAIServer(),
        checker=FakeChecker(),
        on_use=lambda _run, entry: seen.append(entry.alias.value),
    )
    await gateway.check("claim", "evidence", ctx=FakeCtx())
    assert seen == ["checker"]


# --- retries (CLOUD only) -----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cloud_retries_503_with_backoff_and_succeeds() -> None:
    delays: list[float] = []

    async def fake_sleep(s: float) -> None:
        delays.append(s)

    server = FakeOpenAIServer().script(
        Reply(status=503), Reply(status=503), Reply(content="recovered")
    )
    gateway, _ = make_gateway(standard_models(), "cloud", server, retries=2, sleep=fake_sleep)
    ctx = FakeCtx()
    result = await gateway.chat("strong", MESSAGES, ctx=ctx)
    assert result.text == "recovered"
    assert delays == [2.0, 4.0]
    assert len(server.requests) == 3
    assert [p.error_type for p in ctx.events.payloads("llm.call")] == [
        "MODEL_UNAVAILABLE",
        "MODEL_UNAVAILABLE",
        None,
    ]


@pytest.mark.asyncio
async def test_cloud_retries_429_only_when_retry_after_within_cap() -> None:
    delays: list[float] = []

    async def fake_sleep(s: float) -> None:
        delays.append(s)

    server = FakeOpenAIServer().script(
        Reply(status=429, headers=(("Retry-After", "5"),)),
        Reply(content="ok"),
    )
    gateway, _ = make_gateway(standard_models(), "cloud", server, retries=2, sleep=fake_sleep)
    assert (await gateway.chat("strong", MESSAGES, ctx=FakeCtx())).text == "ok"
    assert delays == [5.0]

    # Missing Retry-After on 429 falls back to bounded backoff; large Retry-After fails cleanly.
    delays.clear()
    srv_no_hdr = FakeOpenAIServer().script(Reply(status=429), Reply(content="ok_no_hdr"))
    gw_no_hdr, _ = make_gateway(standard_models(), "cloud", srv_no_hdr, retries=2, sleep=fake_sleep)
    assert (await gw_no_hdr.chat("strong", MESSAGES, ctx=FakeCtx())).text == "ok_no_hdr"
    assert delays == [15.0]

    delays.clear()
    srv = FakeOpenAIServer().script(
        Reply(status=429, headers=(("Retry-After", "120"),)), Reply(content="nope")
    )
    gw, _ = make_gateway(standard_models(), "cloud", srv, retries=2, sleep=fake_sleep)
    with pytest.raises(ModelUnavailable):
        await gw.chat("strong", MESSAGES, ctx=FakeCtx())
    assert delays == []
    assert len(srv.requests) == 1


@pytest.mark.asyncio
async def test_local_and_non_retryable_errors_are_not_retried() -> None:
    delays: list[float] = []

    async def fake_sleep(s: float) -> None:
        delays.append(s)

    srv_401 = FakeOpenAIServer().script(Reply(status=401), Reply(content="never"))
    gw_cloud, _ = make_gateway(standard_models(), "cloud", srv_401, retries=2, sleep=fake_sleep)
    with pytest.raises(ModelUnavailable):
        await gw_cloud.chat("strong", MESSAGES, ctx=FakeCtx())
    assert delays == []
    assert len(srv_401.requests) == 1

    srv_local = FakeOpenAIServer().script(Reply(status=503), Reply(content="never"))
    gw_local, _ = make_gateway(standard_models(), "private", srv_local, retries=2, sleep=fake_sleep)
    with pytest.raises(ModelUnavailable):
        await gw_local.chat("strong", MESSAGES, ctx=FakeCtx())
    assert delays == []
    assert len(srv_local.requests) == 1


@pytest.mark.asyncio
async def test_stream_chat_emits_deltas_strips_thought_and_records_ttfc() -> None:
    import json

    import httpx

    from amber.core.llm.gateway import LLMGateway
    from amber.core.llm.openai_compat import StreamChunk

    sse_lines = [
        {
            "id": "c1",
            "model": "gemini-3.1-flash-lite",
            "object": "chat.completion.chunk",
            "choices": [{"index": 0, "delta": {"role": "assistant", "content": "<thought>plan"}}],
        },
        {
            "id": "c1",
            "model": "gemini-3.1-flash-lite",
            "object": "chat.completion.chunk",
            "choices": [{"index": 0, "delta": {"content": " step</thought>Hello "}}],
        },
        {
            "id": "c1",
            "model": "gemini-3.1-flash-lite",
            "object": "chat.completion.chunk",
            "choices": [{"index": 0, "delta": {"content": "world"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17},
        },
    ]
    payload = "".join(f"data: {json.dumps(x)}\n\n" for x in sse_lines) + "data: [DONE]\n\n"

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        assert body["stream"] is True
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=payload.encode("utf-8"),
        )

    transport = httpx.MockTransport(handler)
    from tests.unit.llm.helpers import CAPS, ENV, models_file

    gateway = LLMGateway(
        standard_models(),
        "cloud",
        get_http_client=lambda caller, purpose: httpx.AsyncClient(transport=transport),
        environ=ENV,
    )
    chunks: list[StreamChunk] = []
    ctx = FakeCtx()
    result = await gateway.chat("strong", MESSAGES, ctx=ctx, on_delta=chunks.append)
    assert result.text == "Hello world"
    assert [(c.kind, c.text) for c in chunks] == [
        ("thought", "plan step"),
        ("text", "Hello "),
        ("text", "world"),
    ]
    llm_call = ctx.events.payloads("llm.call")[0]
    assert llm_call.time_to_first_chunk_ms is not None
    assert llm_call.tokens_in == 12
    assert llm_call.tokens_out == 5

    _ = (CAPS, models_file)


@pytest.mark.asyncio
async def test_vision_capability_check_and_blob_data_uri_redaction() -> None:
    import json

    server = FakeOpenAIServer().script(Reply(content="Blue"))
    gateway, _ = make_gateway(standard_models(), "cloud", server)
    ctx = FakeCtx()
    img_msgs = [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "Inspect"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA1234"}},
            ],
        }
    ]
    res = await gateway.chat("strong", img_msgs, ctx=ctx)
    assert res.text == "Blue"
    saved_blob = json.loads(next(iter(ctx.blobs.stored.values()))[0].decode())
    url_val = saved_blob["messages"][0]["content"][1]["image_url"]["url"]
    assert url_val.startswith("<data-uri:sha256:")

    models = standard_models()
    models.capabilities["byok:alpha"] = models.capabilities["byok:alpha"].model_copy(
        update={"vision": False}
    )
    gw_no_vision, _ = make_gateway(models, "cloud", FakeOpenAIServer())
    with pytest.raises(ModelUnavailable, match="no vision capability"):
        await gw_no_vision.chat("strong", img_msgs, ctx=FakeCtx())


@pytest.mark.asyncio
async def test_gemini_search_web_and_429_handling() -> None:
    import json

    import httpx

    from amber.core.llm.gateway import LLMGateway
    from tests.unit.llm.helpers import ENV

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/v1/models/alpha-mid-1:generateContent")
        body = json.loads(request.content.decode())
        assert body["tools"] == [{"google_search": {}}]
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [{"text": "UL 2200 is the stationary genset standard."}]
                        },
                        "groundingMetadata": {
                            "webSearchQueries": ["UL 2200 standard"],
                            "groundingChunks": [
                                {"web": {"uri": "https://example.org/ul2200", "title": "UL 2200"}}
                            ],
                        },
                    }
                ],
                "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 8},
            },
        )

    gw = LLMGateway(
        standard_models(),
        "cloud",
        get_http_client=lambda caller, purpose: httpx.AsyncClient(
            transport=httpx.MockTransport(handler)
        ),
        environ=ENV,
    )
    out = await gw.search_web("mid", "UL 2200 standard", ctx=FakeCtx())
    assert "UL 2200" in out.summary
    assert [(s.title, s.url) for s in out.sources] == [("UL 2200", "https://example.org/ul2200")]

    def quota_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": {"code": 429, "message": "quota"}})

    gw_quota = LLMGateway(
        standard_models(),
        "cloud",
        get_http_client=lambda caller, purpose: httpx.AsyncClient(
            transport=httpx.MockTransport(quota_handler)
        ),
        environ=ENV,
    )
    q_out = await gw_quota.search_web("mid", "UL 2200", ctx=FakeCtx())
    assert q_out.quota_exceeded is True
    assert "429" in (q_out.error or "")


@pytest.mark.asyncio
async def test_stream_chat_separates_gemini_null_index_tool_calls() -> None:
    import json

    import httpx

    from amber.core.llm.gateway import LLMGateway
    from tests.unit.llm.helpers import ENV

    chunks = [
        {
            "id": "g1",
            "model": "gemini-3.1-flash-lite",
            "object": "chat.completion.chunk",
            "choices": [
                {
                    "index": 0,
                    "delta": {
                        "role": "assistant",
                        "tool_calls": [
                            {
                                "index": None,
                                "id": "call_1",
                                "type": "function",
                                "function": {"name": "first_tool", "arguments": '{"a": 1}'},
                            }
                        ],
                    },
                    "finish_reason": None,
                }
            ],
        },
        {
            "id": "g1",
            "model": "gemini-3.1-flash-lite",
            "object": "chat.completion.chunk",
            "choices": [
                {
                    "index": 0,
                    "delta": {
                        "role": "assistant",
                        "tool_calls": [
                            {
                                "index": None,
                                "id": "call_2",
                                "type": "function",
                                "function": {"name": "second_tool", "arguments": '{"b": 2}'},
                            }
                        ],
                    },
                    "finish_reason": "stop",
                }
            ],
        },
    ]
    sse = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=sse)

    gw = LLMGateway(
        standard_models(),
        "cloud",
        get_http_client=lambda caller, purpose: httpx.AsyncClient(
            transport=httpx.MockTransport(handler)
        ),
        environ=ENV,
    )
    res = await gw.chat("strong", MESSAGES, ctx=FakeCtx(), on_delta=lambda _c: None)
    assert [(c.id, c.name, c.arguments) for c in res.tool_calls] == [
        ("call_1", "first_tool", {"a": 1}),
        ("call_2", "second_tool", {"b": 2}),
    ]
