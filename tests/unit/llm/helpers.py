"""Builders shared by the core/llm unit tests: model entries, a fake run context, a gateway."""

from __future__ import annotations

import hashlib
import itertools
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

import httpx

from amber.core.contract.events import TraceBlobRef
from amber.core.contract.registries import DataClass
from amber.core.llm import LLMGateway, ModelEntry, ModelsFile, StubEgressGuard
from amber.core.llm.egress_stub import stub_http_client_factory
from tests.fakes.checker import FakeChecker
from tests.unit.llm.fake_openai import FakeOpenAIServer

SHA = "sha256:" + "a" * 64
ENV = {"AMBER_ALPHA_KEY": "test-key-alpha", "AMBER_BETA_KEY": "test-key-beta"}

CAPS: dict[str, dict[str, Any]] = {
    "byok:alpha": {
        "json_schema": True,
        "tools": True,
        "logprobs": True,
        "vision": True,
        "max_context": 128000,
        "reasoning": False,
        "basis": "test fixture",
    },
    "byok:beta": {
        "json_schema": True,
        "tools": True,
        "logprobs": False,
        "vision": False,
        "max_context": 64000,
        "reasoning": False,
        "basis": "test fixture",
    },
    "llamacpp": {
        "json_schema": True,
        "tools": True,
        "logprobs": True,
        "vision": False,
        "max_context": 32768,
        "reasoning": True,
        "basis": "test fixture",
    },
    "minicheck": {
        "json_schema": False,
        "tools": False,
        "logprobs": False,
        "vision": False,
        "max_context": 2048,
        "reasoning": False,
        "basis": "test fixture",
    },
}


def cloud(
    alias: str, provider: str = "byok:alpha", family: str | None = "alpha", **kw: Any
) -> dict[str, Any]:
    name = provider.split(":")[-1]
    return {
        "location": "CLOUD",
        "provider": provider,
        "base_url": f"https://api.{name}.example/v1",
        "api_key_env": f"AMBER_{name.upper()}_KEY",
        "model_id": f"{name}-{alias}-1",
        "family": family,
        "ctx_tokens": 64000,
        "licence": "provider-terms",
        "decision_ref": "HD-test",
        "basis": "test fixture",
    } | kw


def local(alias: str, **kw: Any) -> dict[str, Any]:
    checker = alias == "checker"
    return {
        "location": "LOCAL",
        "provider": "minicheck" if checker else "llamacpp",
        "base_url": "http://checker:8081" if checker else "http://llm:8080/v1",
        "model_id": "minicheck-flan-t5-large" if checker else f"local-{alias}-q4",
        "family": "t5" if checker else "qwen",
        "weights_sha256": SHA,
        "ctx_tokens": 2048 if checker else 32768,
        "licence": "MIT" if checker else "Apache-2.0",
        "decision_ref": "HD-test",
        "basis": "test fixture",
    } | kw


def models_file(
    profiles: Mapping[str, Mapping[str, Mapping[str, Any]]],
    costs: list[dict[str, Any]] | None = None,
) -> ModelsFile:
    return ModelsFile.model_validate(
        {"version": 1, "capabilities": CAPS, "costs": costs or [], "profiles": profiles}
    )


def standard_models() -> ModelsFile:
    """cloud: alpha for the producers, beta for the reviewer; private: everything local."""
    producers = {a: cloud(a) for a in ("small", "mid", "strong", "vlm")}
    return models_file(
        {
            "cloud": producers
            | {"reviewer": cloud("reviewer", "byok:beta", "beta"), "checker": local("checker")},
            "private": {a: local(a) for a in ("small", "mid", "strong", "reviewer", "checker")},
        },
        costs=[
            {
                "model_id": "alpha-strong-1",
                "currency": "USD",
                "input_per_mtok": "2.00",
                "output_per_mtok": "8.00",
                "basis": "test fixture",
            }
        ],
    )


@dataclass(frozen=True)
class FakeRequest:
    request_id: str = "req-1"
    correlation_id: str = "corr-1"
    project_id: str = "proj-1"


@dataclass
class FakeEvents:
    emitted: list[tuple[str, Any]] = field(default_factory=list[tuple[str, Any]])

    def emit(self, kind: str, payload: Any) -> None:
        self.emitted.append((kind, payload))

    def kinds(self) -> list[str]:
        return [k for k, _ in self.emitted]

    def payloads(self, kind: str) -> list[Any]:
        return [p for k, p in self.emitted if k == kind]


@dataclass
class FakeBlobs:
    stored: dict[str, tuple[bytes, DataClass]] = field(
        default_factory=dict[str, tuple[bytes, DataClass]]
    )

    def put(self, data: bytes, *, data_class: DataClass) -> TraceBlobRef:
        digest = hashlib.sha256(data).hexdigest()
        ref = f"blob:{digest[:16]}"
        self.stored[ref] = (data, data_class)
        return TraceBlobRef(ref=ref, sha256=digest, bytes=len(data), data_class=data_class)


@dataclass
class FakeCtx:
    run_id: str = "run-1"
    specialist_id: str = "compliance"
    request: FakeRequest = field(default_factory=FakeRequest)
    scope_ids: frozenset[str] = frozenset({"scope-a"})
    events: FakeEvents = field(default_factory=FakeEvents)
    blobs: FakeBlobs = field(default_factory=FakeBlobs)


def routed(server: FakeOpenAIServer, checker: FakeChecker | None = None) -> httpx.MockTransport:
    """One transport for both services: `/v1/check` goes to the checker, the rest to the server."""
    llm = server.transport()
    check = (checker or FakeChecker()).transport()

    def handle(request: httpx.Request) -> httpx.Response:
        target = check if request.url.path.endswith("/v1/check") else llm
        return target.handle_request(request)

    return httpx.MockTransport(handle)


def counter_ids() -> Callable[[], str]:
    counter = itertools.count(1)
    return lambda: f"call-{next(counter)}"


def fixed_clock() -> Callable[[], float]:
    ticks = itertools.count(0)
    return lambda: next(ticks) * 0.25


def make_gateway(
    models: ModelsFile,
    profile: str,
    server: FakeOpenAIServer,
    *,
    checker: FakeChecker | None = None,
    guard: StubEgressGuard | None = None,
    health: Callable[[ModelEntry], bool] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    on_use: Callable[[str, ModelEntry], None] | None = None,
    retries: int = 0,
    sleep: Callable[[float], Awaitable[None]] | None = None,
) -> tuple[LLMGateway, StubEgressGuard]:
    guard = guard or StubEgressGuard()
    factory = stub_http_client_factory(guard, transport or _async(routed(server, checker)))
    extra: dict[str, Any] = {"retries": retries}
    if sleep is not None:
        extra["sleep"] = sleep
    gateway = LLMGateway(
        models,
        profile,
        get_http_client=factory,
        health=health,
        environ=ENV,
        clock=fixed_clock(),
        new_id=counter_ids(),
        on_use=on_use,
        **extra,
    )
    return gateway, guard


def _async(transport: httpx.MockTransport) -> httpx.AsyncBaseTransport:
    return transport  # MockTransport implements both the sync and async transport interfaces
