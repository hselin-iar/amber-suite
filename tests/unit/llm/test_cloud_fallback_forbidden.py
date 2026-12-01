"""A LOCAL alias that is down gives MODEL_UNAVAILABLE and is never rerouted to cloud (§3.7 #2)."""

from __future__ import annotations

import pytest

from amber.core.contract.events import LlmCallPayload
from amber.core.contract.registries import ErrorCode
from amber.core.llm import ModelEntry, ModelUnavailable
from tests.fakes.checker import FakeChecker
from tests.unit.llm.fake_openai import FakeOpenAIServer
from tests.unit.llm.helpers import FakeCtx, cloud, local, make_gateway, models_file

pytestmark = pytest.mark.asyncio

MESSAGES = [{"role": "user", "content": "Extract the fire rating."}]
CLOUD_HOSTS = {"api.alpha.example:443", "api.beta.example:443"}


def _hybrid():
    """strong and checker are LOCAL; every other alias, and the same model ids, exist in cloud."""
    return models_file(
        {
            "hybrid_test": {
                "small": cloud("small"),
                "mid": cloud("mid"),
                "strong": local("strong"),
                "reviewer": cloud("reviewer", "byok:beta", "beta"),
                "checker": local("checker"),
            },
            "cloud": {"strong": cloud("strong")},
        }
    )


def _assert_no_cloud_call(server: FakeOpenAIServer, intents: list[str]) -> None:
    assert not CLOUD_HOSTS & set(server.hosts), server.hosts
    assert not CLOUD_HOSTS & set(intents), intents
    assert server.requests == []


async def test_local_alias_reported_down_by_health_is_not_called_and_not_rerouted() -> None:
    server = FakeOpenAIServer()

    def health(entry: ModelEntry) -> bool:
        return entry.location != "LOCAL"

    gateway, guard = make_gateway(_hybrid(), "hybrid_test", server, health=health)
    ctx = FakeCtx()

    with pytest.raises(ModelUnavailable) as info:
        await gateway.chat("strong", MESSAGES, ctx=ctx)

    assert info.value.code is ErrorCode.MODEL_UNAVAILABLE
    assert info.value.role == "strong"
    assert server.hosts == []
    assert guard.intents == []
    _assert_no_cloud_call(server, [])
    assert ctx.events.emitted == []


async def test_local_alias_refusing_connections_is_not_rerouted() -> None:
    server = FakeOpenAIServer(down_hosts={"llm:8080"})
    gateway, guard = make_gateway(_hybrid(), "hybrid_test", server)
    ctx = FakeCtx()

    with pytest.raises(ModelUnavailable) as info:
        await gateway.chat("strong", MESSAGES, ctx=ctx)

    assert info.value.code is ErrorCode.MODEL_UNAVAILABLE
    assert server.hosts == ["llm:8080"]
    assert [i.destination for i in guard.intents] == ["llm:8080"]
    _assert_no_cloud_call(server, [i.destination for i in guard.intents])
    (call,) = ctx.events.payloads("llm.call")
    assert isinstance(call, LlmCallPayload)
    assert call.location == "LOCAL"
    assert call.error_type == "MODEL_UNAVAILABLE"
    assert call.completion_ref is None


async def test_local_down_with_schema_and_two_step_is_not_rerouted() -> None:
    server = FakeOpenAIServer(down_hosts={"llm:8080"})
    gateway, guard = make_gateway(_hybrid(), "hybrid_test", server)
    schema = {"type": "object", "properties": {"rating": {"type": "string"}}}

    with pytest.raises(ModelUnavailable):
        await gateway.chat("strong", MESSAGES, response_schema=schema, ctx=FakeCtx())

    _assert_no_cloud_call(server, [i.destination for i in guard.intents])


async def test_local_checker_down_is_not_rerouted() -> None:
    server = FakeOpenAIServer()
    gateway, guard = make_gateway(_hybrid(), "hybrid_test", server, checker=FakeChecker(down=True))

    with pytest.raises(ModelUnavailable):
        await gateway.check(
            "The door is rated 90 minutes.", "Door D1: 90 minute rating", ctx=FakeCtx()
        )

    _assert_no_cloud_call(server, [i.destination for i in guard.intents])


async def test_cloud_aliases_still_work_in_the_same_profile() -> None:
    """Control: the gateway does reach cloud for a CLOUD alias (the tests above are not vacuous)."""
    server = FakeOpenAIServer(down_hosts={"llm:8080"})
    gateway, _ = make_gateway(_hybrid(), "hybrid_test", server)
    await gateway.chat("small", MESSAGES, ctx=FakeCtx())
    assert server.hosts == ["api.alpha.example:443"]
