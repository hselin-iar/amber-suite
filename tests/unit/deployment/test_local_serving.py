"""`deployment/local/serving.py` (A12 12c): llm readiness and props, PD-14 weights from the probe
file (schema v1), PD-13 cached health. HTTP through `httpx.MockTransport`; synthetic data only."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml

from amber.core.contract.tasks.deployment import ModelEntry
from amber.deployment.egress_types import LocalHealth, WeightsVerifier
from amber.deployment.local.serving import (
    LlmProps,
    LlmServing,
    ProbeFileWeights,
    ProbeHealth,
    ServingMismatch,
    ServingNotReady,
    check_ctx,
)
from tests.unit.deployment.dp_helpers import NOW, REPO_ROOT
from tests.unit.deployment.egress_fakes import FakeClock

HEX = "ab" * 32
FIXTURE = REPO_ROOT / "tests" / "fixtures" / "deployment" / "probe_llm.json"


def entry(**overrides: Any) -> ModelEntry:
    data: dict[str, Any] = {
        "alias": "small",
        "location": "LOCAL",
        "provider": "llamacpp",
        "base_url": "http://llm:8080/v1",
        "model_id": "syn-local",
        "weights_sha256": f"sha256:{HEX}",
        "ctx_tokens": 16384,
        "licence": "MIT",
        "decision_ref": "syn",
        "basis": "synthetic",
    }
    data.update(overrides)
    return ModelEntry.model_validate(data)


def probe(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "schema": 1,
        "service": "llm",
        "ts": NOW.isoformat().replace("+00:00", "Z"),
        "default_route": False,
        "egress_unreachable": True,
        "dns_blocked": True,
        "env_present": {"MODEL_FILE": True, "MODEL_SHA256": True},
        "ok": True,
        "weights": {
            "file": "syn-model.gguf",
            "size": 1234,
            "mtime": 1764849600,
            "sha256": HEX,
            "match": True,
        },
    }
    data.update(overrides)
    return data


def write_probe(directory: Path, data: object) -> None:
    (directory / "llm.json").write_text(json.dumps(data), encoding="utf-8")


def client(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


# --- LlmServing --------------------------------------------------------------------------------


class Ticker:
    """Fake monotonic clock + sleep: sleeping advances time, so no test waits."""

    def __init__(self) -> None:
        self.t = 0.0
        self.sleeps = 0

    def monotonic(self) -> float:
        return self.t

    async def sleep(self, seconds: float) -> None:
        self.sleeps += 1
        self.t += seconds


@pytest.mark.asyncio
async def test_wait_ready_polls_until_health_is_200() -> None:
    answers = iter([503, 503, 200])
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(next(answers))

    ticker = Ticker()
    async with client(handler) as http:
        serving = LlmServing(
            "http://llm:8080/v1", http, sleep=ticker.sleep, monotonic=ticker.monotonic
        )
        await serving.wait_ready(timeout_s=10)
    assert seen == ["http://llm:8080/health"] * 3
    assert ticker.sleeps == 2


@pytest.mark.asyncio
async def test_wait_ready_falls_back_to_v1_health() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200 if request.url.path == "/v1/health" else 404)

    async with client(handler) as http:
        await LlmServing("http://llm:8080", http).wait_ready(timeout_s=1)


@pytest.mark.asyncio
async def test_wait_ready_retries_connection_errors_then_times_out() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    ticker = Ticker()
    async with client(handler) as http:
        serving = LlmServing(
            "http://llm:8080/v1", http, sleep=ticker.sleep, monotonic=ticker.monotonic
        )
        with pytest.raises(ServingNotReady) as caught:
            await serving.wait_ready(timeout_s=3)
    assert isinstance(caught.value.__cause__, httpx.ConnectError)
    assert ticker.sleeps == 3


@pytest.mark.asyncio
async def test_wait_ready_raises_an_egress_refusal_at_once() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise PermissionError("egress blocked: PD-1")

    ticker = Ticker()
    async with client(handler) as http:
        serving = LlmServing("http://llm:8080/v1", http, sleep=ticker.sleep)
        with pytest.raises(PermissionError):
            await serving.wait_ready(timeout_s=30)
    assert ticker.sleeps == 0


@pytest.mark.asyncio
async def test_wait_ready_bounds_a_hanging_request_by_the_deadline() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        await asyncio.Event().wait()  # never answers
        raise AssertionError("unreachable")

    transport = httpx.MockTransport(handler)
    async with asyncio.timeout(5), httpx.AsyncClient(transport=transport) as http:
        serving = LlmServing("http://llm:8080/v1", http, poll_interval_s=0.01)
        with pytest.raises(ServingNotReady) as caught:
            await serving.wait_ready(timeout_s=0.05)
    assert isinstance(caught.value.__cause__, TimeoutError)


def props_handler(status: int, body: object) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/props"
        if isinstance(body, bytes):
            return httpx.Response(status, content=body)
        return httpx.Response(status, json=body)

    return handler


@pytest.mark.asyncio
async def test_props_reads_ctx_and_chat_format() -> None:
    body = {
        "default_generation_settings": {"n_ctx": 16384, "params": {"chat_format": "Generic"}},
        "chat_template": "{{ messages }}",
        "build_info": "b1234-abcdef",
    }
    async with client(props_handler(200, body)) as http:
        props = await LlmServing("http://llm:8080/v1", http).props()
    assert props == LlmProps(
        ctx_tokens=16384,
        chat_format="Generic",
        chat_template="{{ messages }}",
        build_info="b1234-abcdef",
    )
    assert props.json_action


@pytest.mark.asyncio
async def test_props_without_chat_format_is_not_json_action() -> None:
    async with client(props_handler(200, {"n_ctx": 8192})) as http:
        props = await LlmServing("http://llm:8080/v1", http).props()
    assert props.ctx_tokens == 8192
    assert props.chat_format is None
    assert not props.json_action


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "body"),
    [
        (503, {"n_ctx": 8192}),
        (200, b"not json"),
        (200, ["n_ctx", 8192]),
        (200, {"default_generation_settings": {}}),
        (200, {"n_ctx": 0}),
        (200, {"n_ctx": True}),
        (200, {"n_ctx": "8192"}),
    ],
)
async def test_props_refuses_unusable_answers(status: int, body: object) -> None:
    async with client(props_handler(status, body)) as http:
        with pytest.raises(ServingMismatch):
            await LlmServing("http://llm:8080/v1", http).props()


def test_check_ctx_refuses_a_server_smaller_than_the_entry() -> None:
    props = LlmProps(ctx_tokens=8192, chat_format=None, chat_template=None, build_info=None)
    with pytest.raises(ServingMismatch, match="8192 < configured 16384"):
        check_ctx(entry(), props)
    check_ctx(entry(ctx_tokens=8192), props)
    check_ctx(entry(ctx_tokens=4096), props)


# --- ProbeFileWeights (PD-14) ------------------------------------------------------------------


def weights(tmp_path: Path, *entries: ModelEntry, clock: FakeClock | None = None) -> Any:
    return ProbeFileWeights(tmp_path, entries or (entry(),), clock or FakeClock(), max_age_s=180)


def test_probe_file_weights_is_a_weights_verifier(tmp_path: Path) -> None:
    verifier: WeightsVerifier = weights(tmp_path)
    write_probe(tmp_path, probe())
    assert verifier.verified("small")


def test_prefixed_and_upper_case_probe_hash_is_normalised(tmp_path: Path) -> None:
    write_probe(tmp_path, probe(weights={**probe()["weights"], "sha256": "sha256:" + HEX.upper()}))
    assert weights(tmp_path).verified("small")


def test_missing_probe_is_not_verified(tmp_path: Path) -> None:
    assert not weights(tmp_path).verified("small")


def test_unknown_alias_is_not_verified(tmp_path: Path) -> None:
    write_probe(tmp_path, probe())
    assert not weights(tmp_path).verified("mid")


@pytest.mark.parametrize(
    "content",
    ["", "{not json", "[1, 2]", "null", "[" * 100_000],
)
def test_unparseable_probe_is_not_verified(tmp_path: Path, content: str) -> None:
    (tmp_path / "llm.json").write_text(content, encoding="utf-8")
    assert not weights(tmp_path).verified("small")


@pytest.mark.parametrize(
    "overrides",
    [
        {"schema": 2},
        {"schema": "1"},
        {"schema": True},
        {"service": "checker"},
        {"ts": "not a time"},
        {"ts": "2026-12-04T12:00:00"},  # naive
        {"ts": 1764849600},
        {"weights": None},
        {"weights": {**probe()["weights"], "match": False}},
        {"weights": {**probe()["weights"], "match": "true"}},
        {"weights": {**probe()["weights"], "sha256": "cd" * 32}},
        {"weights": {**probe()["weights"], "size": "1234"}},
        {"weights": {**probe()["weights"], "mtime": None}},
        {"weights": {k: v for k, v in probe()["weights"].items() if k != "file"}},
    ],
)
def test_malformed_or_mismatching_probe_is_not_verified(
    tmp_path: Path, overrides: dict[str, Any]
) -> None:
    write_probe(tmp_path, probe(**overrides))
    assert not weights(tmp_path).verified("small")


def test_stale_probe_is_not_verified(tmp_path: Path) -> None:
    clock = FakeClock()
    verifier = weights(tmp_path, clock=clock)
    write_probe(tmp_path, probe())
    clock.advance(180)
    assert verifier.verified("small")
    clock.advance(1)
    assert not verifier.verified("small")


def test_probe_dated_in_the_future_is_not_verified(tmp_path: Path) -> None:
    write_probe(tmp_path, probe(ts=(NOW + timedelta(seconds=5)).isoformat()))
    assert not weights(tmp_path).verified("small")


def test_size_or_mtime_change_after_first_verification_is_not_verified(tmp_path: Path) -> None:
    verifier = weights(tmp_path)
    write_probe(tmp_path, probe())
    assert verifier.verified("small")
    for change in ({"size": 1235}, {"mtime": 1764849601}):
        write_probe(tmp_path, probe(weights={**probe()["weights"], **change}))
        assert not verifier.verified("small")
    write_probe(tmp_path, probe())
    assert verifier.verified("small")


def test_zero_placeholder_hash_is_never_verified(tmp_path: Path) -> None:
    zero = "0" * 64
    write_probe(tmp_path, probe(weights={**probe()["weights"], "sha256": zero}))
    assert not weights(tmp_path, entry(weights_sha256=f"sha256:{zero}")).verified("small")


def test_file_name_must_match_when_the_entry_names_one(tmp_path: Path) -> None:
    write_probe(tmp_path, probe(weights={**probe()["weights"], "file": "/models/syn-model.gguf"}))
    assert weights(tmp_path, entry(file_name="syn-model.gguf")).verified("small")
    assert not weights(tmp_path, entry(file_name="other.gguf")).verified("small")


def test_checker_and_cloud_entries_are_never_verified(tmp_path: Path) -> None:
    write_probe(tmp_path, probe())
    checker = entry(alias="checker", provider="minicheck", base_url="http://checker:8081")
    cloud = entry(
        alias="mid",
        location="CLOUD",
        provider="byok:syn",
        base_url="https://api.example.test/v1",
        api_key_env="SYN_KEY",
        weights_sha256=None,
    )
    verifier = weights(tmp_path, checker, cloud)
    assert not verifier.verified("checker")
    assert not verifier.verified("mid")


def checker_entry(**overrides: Any) -> ModelEntry:
    data: dict[str, Any] = {
        "alias": "checker",
        "provider": "minicheck",
        "base_url": "http://checker:8081",
    }
    return entry(**{**data, **overrides})


def checker_probe(**weights_overrides: Any) -> dict[str, Any]:
    base = probe()
    return probe(
        service="checker",
        env_present={"HF_HUB_OFFLINE": True},
        weights={**base["weights"], "file": "WEIGHTS.manifest", **weights_overrides},
    )


def write_checker_probe(directory: Path, data: object) -> None:
    (directory / "checker.json").write_text(json.dumps(data), encoding="utf-8")


def test_checker_entry_is_verified_by_the_checker_probe(tmp_path: Path) -> None:
    write_checker_probe(tmp_path, checker_probe())
    verifier = weights(tmp_path, entry(), checker_entry())
    assert verifier.verified("checker")
    assert verifier.verified_hash("checker") == f"sha256:{HEX}"
    assert not verifier.verified("small")  # no llm.json: each service reads its own probe


def test_checker_entry_ignores_the_llm_probe_and_the_reverse(tmp_path: Path) -> None:
    write_probe(tmp_path, probe())
    write_checker_probe(tmp_path, probe(service="llm"))  # a probe naming another service
    assert not weights(tmp_path, checker_entry()).verified("checker")
    assert weights(tmp_path, entry()).verified("small")


def test_checker_zero_placeholder_hash_is_never_verified(tmp_path: Path) -> None:
    zero = "0" * 64
    write_checker_probe(tmp_path, checker_probe(sha256=zero))
    assert not weights(tmp_path, checker_entry(weights_sha256=f"sha256:{zero}")).verified("checker")


def test_checker_hash_mismatch_is_not_verified(tmp_path: Path) -> None:
    write_checker_probe(tmp_path, checker_probe(sha256="cd" * 32))
    assert not weights(tmp_path, checker_entry()).verified("checker")


def test_checker_match_false_is_not_verified(tmp_path: Path) -> None:
    write_checker_probe(tmp_path, checker_probe(match=False))
    assert not weights(tmp_path, checker_entry()).verified("checker")


def test_checker_stale_probe_is_not_verified(tmp_path: Path) -> None:
    write_checker_probe(tmp_path, checker_probe())
    clock = FakeClock()
    verifier = weights(tmp_path, checker_entry(), clock=clock)
    assert verifier.verified("checker")
    clock.advance(181)
    assert not verifier.verified("checker")


def test_checker_size_or_mtime_change_after_first_reading_is_not_verified(tmp_path: Path) -> None:
    verifier = weights(tmp_path, checker_entry())
    write_checker_probe(tmp_path, checker_probe())
    assert verifier.verified("checker")
    for change in ({"size": 1235}, {"mtime": 1764849601}):
        write_checker_probe(tmp_path, checker_probe(**change))
        assert not verifier.verified("checker")


def test_shipped_private_profile_placeholders_are_never_verified(tmp_path: Path) -> None:
    profile = yaml.safe_load((REPO_ROOT / "config/profiles/private.yaml").read_text())
    entries = [ModelEntry.model_validate(e) for e in profile["model_registry"]]
    write_probe(tmp_path, probe(weights={**probe()["weights"], "sha256": "0" * 64}))
    verifier = ProbeFileWeights(tmp_path, entries, FakeClock())
    assert not any(verifier.verified(e.alias) for e in entries)


@pytest.mark.skipif(not FIXTURE.exists(), reason="shared probe fixture not created yet (WB)")
def test_shared_probe_fixture_is_verified_against_its_own_hash(tmp_path: Path) -> None:
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert set(data) >= {
        "schema",
        "service",
        "ts",
        "default_route",
        "egress_unreachable",
        "dns_blocked",
        "env_present",
        "ok",
        "weights",
    }
    write_probe(tmp_path, data)
    clock = FakeClock(datetime.fromisoformat(data["ts"]) + timedelta(seconds=1))
    sha = data["weights"]["sha256"].removeprefix("sha256:").lower()
    verifier = weights(tmp_path, entry(weights_sha256=f"sha256:{sha}"), clock=clock)
    assert verifier.verified("small") is (data["weights"]["match"] is True)


# --- ProbeHealth (PD-13) -----------------------------------------------------------------------

URLS = {"llm": "http://llm:8080/health", "checker": "http://checker:8081/health"}


class CountingHandler:
    def __init__(self, status: dict[str, int | Exception]) -> None:
        self.status = status
        self.calls = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        answer = self.status[request.url.host]
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(answer)


@pytest.mark.asyncio
async def test_probe_health_caches_the_last_poll_and_never_does_io() -> None:
    handler = CountingHandler({"llm": 200, "checker": 503})
    clock = FakeClock()
    async with client(handler) as http:
        health: LocalHealth = ProbeHealth(URLS, http, clock, max_age_s=180)
        assert not health.healthy("llm")  # never polled
        assert isinstance(health, ProbeHealth)
        await health.poll()
    assert handler.calls == 2
    assert health.healthy("llm")
    assert not health.healthy("checker")
    assert not health.healthy("parser")
    assert handler.calls == 2


@pytest.mark.asyncio
async def test_probe_health_goes_stale_without_polls() -> None:
    clock = FakeClock()
    async with client(CountingHandler({"llm": 200, "checker": 200})) as http:
        health = ProbeHealth(URLS, http, clock, max_age_s=180)
        await health.poll()
    clock.advance(180)
    assert health.healthy("llm")
    clock.advance(1)
    assert not health.healthy("llm")


@pytest.mark.asyncio
async def test_probe_health_marks_a_transport_error_unhealthy() -> None:
    handler = CountingHandler({"llm": 200, "checker": 200})
    clock = FakeClock()
    async with client(handler) as http:
        health = ProbeHealth(URLS, http, clock)
        await health.poll()
        assert health.healthy("checker")
        handler.status["checker"] = httpx.ConnectError("refused")
        await health.poll()
    assert health.healthy("llm")
    assert not health.healthy("checker")


@pytest.mark.asyncio
async def test_probe_health_propagates_an_egress_refusal() -> None:
    handler = CountingHandler({"llm": PermissionError("egress blocked: PD-1"), "checker": 200})
    async with client(handler) as http:
        health = ProbeHealth(URLS, http, FakeClock())
        with pytest.raises(PermissionError):
            await health.poll()
    assert not health.healthy("llm")
