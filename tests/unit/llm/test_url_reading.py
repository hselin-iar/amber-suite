"""URL reading over HTTP (SSRF limits), reviewer key fallback, stream errors, config hygiene."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml

from amber.core.llm import gemini_search
from amber.core.llm.egress_stub import StubEgressGuard, stub_http_client_factory
from amber.core.llm.errors import EgressDenied, ModelUnavailable
from amber.core.llm.gemini_search import GeminiSearchClient
from amber.core.llm.models import ModelEntry
from amber.core.llm.openai_compat import OpenAICompatAdapter
from tests.unit.llm.helpers import cloud

ROOT = Path(__file__).resolve().parents[3]
PUBLIC = "93.184.216.34"
HOSTS = {"oem.test": PUBLIC, "api.openai.com": PUBLIC, "intranet.test": "10.0.0.5"}


async def _resolve(host: str, port: int) -> list[str]:
    return [HOSTS.get(host, host)]


def _entry(**update: Any) -> ModelEntry:
    base = ModelEntry.model_validate({**cloud("strong"), "alias": "strong"})
    return base.model_copy(
        update={
            "provider": "byok:openai",
            "base_url": "https://api.openai.com/v1",
            "api_key_env": "OPENAI_API_KEY",
            **update,
        }
    )


def _chat_ok() -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "r",
            "model": "m",
            "choices": [
                {"index": 0, "message": {"role": "assistant", "content": "ok"}},
            ],
        },
    )


async def _read(
    handler: Callable[[httpx.Request], httpx.Response],
    urls: list[str],
    *,
    guard: StubEgressGuard | None = None,
) -> tuple[Any, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def route(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _chat_ok() if request.url.host == "api.openai.com" else handler(request)

    environ = {"OPENAI_API_KEY": "k"}
    factory = stub_http_client_factory(guard, httpx.MockTransport(route))
    client = GeminiSearchClient(factory, environ=environ, resolve=_resolve)
    from amber.core.llm.egress_stub import call_context

    with call_context(
        run_id="r",
        request_id="q",
        correlation_id="c",
        project_id="p",
        scope_id="s",
        caller="core",
        channel="llm",
        call_kind="model",
        purpose="llm.chat",
    ):
        outcome = await client.read_urls(_entry(), urls, "q", environ=environ)
    return outcome, seen


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://oem.test/x",
        "http://127.0.0.1/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://169.254.169.254/latest/meta-data",
        "http://intranet.test/",
        "http://192.168.1.1/",
        "http://100.64.0.1/",
        "http://224.0.0.1/",
        "http://0.0.0.0/",
    ],
)
@pytest.mark.asyncio
async def test_unsafe_url_is_never_requested(url: str) -> None:
    outcome, seen = await _read(lambda r: httpx.Response(200, text="secret"), [url])
    assert seen == []
    assert outcome.error is not None


@pytest.mark.asyncio
async def test_redirect_to_private_address_is_not_followed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "http://169.254.169.254/"})

    outcome, seen = await _read(handler, ["http://oem.test/a"])
    assert [r.url.host for r in seen] == ["oem.test"]
    assert "refused" in str(outcome.error)


@pytest.mark.asyncio
async def test_redirects_are_followed_and_capped() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/ok":
            return httpx.Response(200, text="rated 500 kW")
        if request.url.path == "/a":
            return httpx.Response(301, headers={"location": "/ok"})
        return httpx.Response(302, headers={"location": "/loop"})

    outcome, _ = await _read(handler, ["http://oem.test/a"])
    assert outcome.error is None
    outcome, seen = await _read(handler, ["http://oem.test/loop"])
    assert len(seen) == gemini_search.MAX_REDIRECTS + 1
    assert "redirects" in str(outcome.error)


@pytest.mark.asyncio
async def test_body_is_streamed_and_capped() -> None:
    sent = 0

    class Endless(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            nonlocal sent
            for _ in range(10_000):
                sent += 65_536
                yield b"a" * 65_536

    outcome, _ = await _read(lambda r: httpx.Response(200, stream=Endless()), ["http://oem.test/"])
    assert outcome.error is None
    assert sent <= gemini_search.MAX_BYTES + 65_536


@pytest.mark.asyncio
async def test_url_count_is_capped() -> None:
    urls = [f"http://oem.test/{i}" for i in range(20)]
    outcome, seen = await _read(lambda r: httpx.Response(200, text="x"), urls)
    assert sum(r.url.host == "oem.test" for r in seen) == gemini_search.MAX_URLS
    assert "limit" in str(outcome.error)


@pytest.mark.asyncio
async def test_total_time_is_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gemini_search, "TOTAL_TIMEOUT_S", 0.05)

    class Slow(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            await asyncio.sleep(5)
            yield b"x"

    started = time.monotonic()
    outcome, _ = await _read(lambda r: httpx.Response(200, stream=Slow()), ["http://oem.test/"])
    assert time.monotonic() - started < 2
    assert "Timeout" in str(outcome.error)


@pytest.mark.asyncio
async def test_egress_refusal_is_not_a_soft_url_error() -> None:
    guard = StubEgressGuard(deny=lambda intent: intent.destination.startswith("oem.test"))
    with pytest.raises(EgressDenied):
        await _read(lambda r: httpx.Response(200, text="x"), ["http://oem.test/"], guard=guard)


@pytest.mark.parametrize("hostile", ["<script" * 40_000, "<" * 200_000, "<style>" * 30_000])
def test_html_stripping_is_linear(hostile: str) -> None:
    started = time.monotonic()
    gemini_search.strip_html(hostile)
    assert time.monotonic() - started < 1


def test_html_stripping_keeps_text() -> None:
    html = "<p>500&nbsp;kW</p><SCRIPT type=x>evil()</SCRIPT ><style>a{}</style><b>480 V</b>"
    assert gemini_search.strip_html(html) == "500 kW 480 V"


@pytest.mark.parametrize(
    ("reviewer_url", "falls_back"),
    [("https://api.primary.test/v1", True), ("https://api.other.test/v1", False)],
)
@pytest.mark.asyncio
async def test_reviewer_key_falls_back_only_on_the_primary_host(
    reviewer_url: str, falls_back: bool
) -> None:
    from amber.core.llm import LLMGateway
    from tests.unit.llm.helpers import FakeCtx, standard_models

    models = standard_models()
    entries = models.profiles["cloud"]
    for alias, key, url in (
        ("strong", "AMBER_PRIMARY_API_KEY", "https://api.primary.test/v1"),
        ("reviewer", "AMBER_REVIEWER_API_KEY", reviewer_url),
    ):
        from amber.core.contract.registries import RoleAlias

        entries[RoleAlias(alias)] = entries[RoleAlias.STRONG].model_copy(
            update={"alias": RoleAlias(alias), "api_key_env": key, "base_url": url}
        )
    keys: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        keys.append(request.headers["authorization"])
        return _chat_ok()

    gateway = LLMGateway(
        models,
        "cloud",
        get_http_client=stub_http_client_factory(transport=httpx.MockTransport(handler)),
        environ={"AMBER_PRIMARY_API_KEY": "primary"},
    )
    call = gateway.chat("reviewer", [{"role": "user", "content": "x"}], ctx=FakeCtx())
    if falls_back:
        await call
        assert keys == ["Bearer primary"]
    else:
        with pytest.raises(ModelUnavailable):
            await call
        assert keys == []


def _sse(delta: str) -> bytes:
    chunk = {"id": "c", "model": "m", "choices": [{"index": 0, "delta": {"content": delta}}]}
    return f"data: {json.dumps(chunk)}\n\n".encode()


@pytest.mark.parametrize(
    ("first", "failure", "retryable"),
    [
        (b"", httpx.ReadTimeout("slow"), True),
        (_sse("hello"), httpx.ReadError("reset"), False),
        (_sse("hello"), None, False),
    ],
)
@pytest.mark.asyncio
async def test_mid_stream_failure_is_model_unavailable(
    first: bytes, failure: Exception | None, retryable: bool
) -> None:
    class Broken(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield first
            if failure is not None:
                raise failure
            yield b'data: {"error": {"message": "overloaded"}}\n\n'

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=Broken())

    adapter = OpenAICompatAdapter(
        lambda c, p: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        environ={"OPENAI_API_KEY": "k"},
    )
    with pytest.raises(ModelUnavailable) as raised:
        async for _ in adapter.stream_complete(_entry(), messages=[]):
            pass
    assert raised.value.retryable is retryable


class _NoDuplicates(yaml.SafeLoader):
    def construct_mapping(self, node: Any, deep: bool = False) -> Any:
        keys = [key.value for key, _ in node.value]
        assert len(keys) == len(set(keys)), f"duplicate keys at {node.start_mark}: {keys}"
        return super().construct_mapping(node, deep)


def test_models_yaml_has_no_duplicate_keys() -> None:
    yaml.load((ROOT / "config/models.yaml").read_text(), Loader=_NoDuplicates)


def test_hybrid_model_entries_share_the_pending_decision_ref() -> None:
    profile = yaml.safe_load((ROOT / "config/profiles/hybrid.yaml").read_text())
    refs = {e["entry_id"]: e["decision_ref"] for e in profile["allowlist"] if e["kind"] == "model"}
    assert refs == {"byok-primary": "pending-nilesh-a5", "byok-reviewer": "pending-nilesh-a5"}
