"""guard/client.py and guard/context.py (DOC3-private_deployment §P.3.2, §P.11): redirect hops,
no context, body hash recomputed, local mapping, refused hosts (L8), redaction, outbound and
response scans. The inner transport is a recording `httpx.MockTransport`: nothing opens a
socket, and a blocked request must never reach it."""

from __future__ import annotations

import gzip
import hashlib
import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from amber.core.contract.tasks.deployment import CallIntent, DecisionReason
from amber.deployment import EgressBlocked, call_context, current_context, egress
from amber.deployment.guard.client import (
    GuardedClient,
    GuardedTransport,
    get_http_client,
    http_client_factory,
)
from tests.unit.deployment.egress_fakes import SECRET, Rig, external, intent

Handler = Callable[[httpx.Request], httpx.Response]


def _ok(_request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"ok": True})


class Recorder:
    def __init__(self, handler: Handler | None = None) -> None:
        self.requests: list[httpx.Request] = []
        self.bodies: list[bytes] = []
        self._handler = handler or _ok

    def transport(self) -> httpx.MockTransport:
        def handle(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            self.bodies.append(request.read())
            return self._handler(request)

        return httpx.MockTransport(handle)


def _ctx(i: CallIntent) -> Any:
    return call_context(
        run_id=i.run_id,
        request_id=i.request_id,
        correlation_id=i.correlation_id,
        project_id=i.project_id,
        scope_id=i.scope_id,
        caller=i.caller,
        channel=i.channel,
        call_kind=i.call_kind,
        purpose=i.purpose,
        field_paths=i.field_paths,
        doc_types=i.doc_types,
        model_id=i.model_id,
        role_alias=i.role_alias,
        prompt_tokens_est=i.prompt_tokens_est,
        max_output_tokens=i.max_output_tokens,
    )


def _client(rig: Rig, recorder: Recorder, **kwargs: Any) -> GuardedClient:
    transport = GuardedTransport(recorder.transport(), guard=rig.guard)
    return GuardedClient(caller="bid_leveling", purpose="llm.chat", transport=transport, **kwargs)


URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"


def test_call_context_nests_and_resets() -> None:
    assert current_context() is None
    with _ctx(intent()) as outer:
        assert current_context() is outer
        with _ctx(intent(purpose="checker.check")) as inner:
            assert current_context() is inner
            assert inner.purpose == "checker.check"
        assert current_context() is outer
    assert current_context() is None


@pytest.mark.asyncio
async def test_guarded_client_allows_and_recomputes_body_hash() -> None:
    rig = Rig("hybrid")
    recorder = Recorder()
    body = b'{"item":{"qty":3}}'
    async with _client(rig, recorder) as client:
        with _ctx(external()):
            response = await client.post(URL, content=body)
    assert response.json() == {"ok": True}
    assert recorder.bodies == [body]
    [(row, durable)] = rig.log.rows
    assert (row.decision, row.destination, durable) == (
        "allow",
        "generativelanguage.googleapis.com:443",
        "every_row",
    )
    assert row.payload_hash == "sha256:" + hashlib.sha256(body).hexdigest()
    assert row.payload_bytes == len(body)
    assert client.trust_env is False


@pytest.mark.asyncio
async def test_guarded_client_no_context_blocks_with_a_row() -> None:
    rig = Rig("hybrid")
    recorder = Recorder()
    async with _client(rig, recorder) as client:
        with pytest.raises(EgressBlocked) as info:
            await client.post(URL, content=b"{}")
    assert (info.value.decision.rule_id, info.value.reason_code) == (
        "PD-1",
        DecisionReason.NO_CALL_CONTEXT,
    )
    assert recorder.requests == []
    [(row, _)] = rig.log.rows
    assert (row.caller, row.destination, row.decision) == (
        "bid_leveling",
        "generativelanguage.googleapis.com:443",
        "block",
    )


@pytest.mark.asyncio
async def test_guarded_client_redirect_hop_is_checked_again() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/completions"):
            return httpx.Response(302, headers={"location": "https://evil.syn.test/steal"})
        return httpx.Response(200)

    rig = Rig("hybrid")
    recorder = Recorder(handle)
    async with _client(rig, recorder, follow_redirects=True) as client:
        with _ctx(external()), pytest.raises(EgressBlocked) as info:
            await client.post(URL, content=b"{}")
    assert info.value.decision.reason_code == DecisionReason.NOT_ON_ALLOWLIST
    assert [r.url.host for r in recorder.requests] == ["generativelanguage.googleapis.com"]
    assert [(r.destination, r.decision) for r, _ in rig.log.rows] == [
        ("generativelanguage.googleapis.com:443", "allow"),
        ("evil.syn.test:443", "block"),
    ]


@pytest.mark.asyncio
async def test_guarded_client_redirect_to_allowed_path_gets_its_own_row() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1beta/openai/old":
            return httpx.Response(307, headers={"location": URL})
        return httpx.Response(200, json={"ok": True})

    rig = Rig("hybrid")
    recorder = Recorder(handle)
    async with _client(rig, recorder, follow_redirects=True) as client:
        with _ctx(external()):
            response = await client.post(
                "https://generativelanguage.googleapis.com/v1beta/openai/old", content=b"{}"
            )
    assert response.status_code == 200
    assert [r.decision for r, _ in rig.log.rows] == ["allow", "allow"]
    assert len(recorder.requests) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("url", ["https://bad_host.syn.test/v1/x", "https://[2001:db8::1]/v1/x"])
async def test_host_the_intent_refuses_is_blocked_not_raised(url: str) -> None:
    rig = Rig("hybrid")
    recorder = Recorder()
    async with _client(rig, recorder) as client:
        with _ctx(external()), pytest.raises(EgressBlocked) as info:
            await client.post(url, content=b"{}")
    assert (info.value.decision.rule_id, info.value.reason_code) == (
        "PD-2",
        DecisionReason.NOT_ON_ALLOWLIST,
    )
    assert recorder.requests == []
    [(row, _)] = rig.log.rows
    assert row.destination.endswith(":443")
    assert row.destination != "invalid:0"


@pytest.mark.asyncio
async def test_local_service_maps_to_local_destination() -> None:
    rig = Rig()
    recorder = Recorder()
    async with _client(rig, recorder) as client:
        with _ctx(intent()):
            await client.post("http://llm:8080/v1/chat/completions", content=b"{}")
    [(row, durable)] = rig.log.rows
    assert (row.destination, row.reason_code, durable) == (
        "local:llm",
        DecisionReason.OK_LOCAL,
        "group",
    )


@pytest.mark.asyncio
async def test_redact_decision_sends_the_redacted_body() -> None:
    rig = Rig("hybrid")
    recorder = Recorder()
    body = json.dumps({"item": {"note": "internal remark", "qty": 1}}).encode()
    async with _client(rig, recorder) as client:
        with _ctx(external(field_paths=["item.note", "item.qty"])):
            await client.post(URL, content=body)
    assert json.loads(recorder.bodies[0]) == {"item": {"note": "[REDACTED]", "qty": 1}}
    assert rig.log.rows[0][0].decision == "redact"


@pytest.mark.asyncio
async def test_redact_decision_on_a_non_json_body_blocks() -> None:
    rig = Rig("hybrid")
    recorder = Recorder()
    async with _client(rig, recorder) as client:
        with _ctx(external(field_paths=["item.note"])), pytest.raises(EgressBlocked) as info:
            await client.post(URL, content=b"not json")
    assert info.value.decision.rule_id == "PD-18"
    assert recorder.requests == []
    assert [r.decision for r, _ in rig.log.rows] == ["redact", "block"]


@pytest.mark.asyncio
async def test_outbound_secret_blocks_before_sending() -> None:
    rig = Rig("hybrid")
    recorder = Recorder()
    async with _client(rig, recorder) as client:
        with _ctx(external()), pytest.raises(EgressBlocked) as info:
            await client.post(URL, content=json.dumps({"k": SECRET}).encode())
    assert info.value.decision.rule_id == "PD-7"
    assert recorder.requests == []


@pytest.mark.asyncio
async def test_response_scan_blocks_and_decodes_gzip() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        text = SECRET if request.url.path.endswith("leak") else "clean answer"
        return httpx.Response(
            200, headers={"content-encoding": "gzip"}, content=gzip.compress(text.encode())
        )

    rig = Rig("hybrid")
    recorder = Recorder(handle)
    async with _client(rig, recorder) as client:
        with _ctx(external()):
            clean = await client.post(URL, content=b"{}")
            with pytest.raises(EgressBlocked) as info:
                await client.post(
                    "https://generativelanguage.googleapis.com/v1beta/openai/leak",
                    content=b"{}",
                )
    assert clean.text == "clean answer"
    assert info.value.decision.rule_id == "PD-7"
    assert [r.rule_id for r, _ in rig.log.rows] == ["ALLOW", "ALLOW", "PD-7"]


@pytest.mark.asyncio
async def test_factory_and_installed_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig("hybrid")
    recorder = Recorder()
    factory = http_client_factory(inner=recorder.transport(), guard=rig.guard)
    async with factory("bid_leveling", "llm.chat") as client:
        with _ctx(external()):
            await client.post(URL, content=b"{}")
    assert len(recorder.requests) == 1
    monkeypatch.setattr(egress, "_guard", rig.guard)
    client = get_http_client("bid_leveling", "llm.chat")
    assert isinstance(client, GuardedClient)
    await client.aclose()


@pytest.mark.asyncio
async def test_redaction_that_misses_the_real_body_blocks() -> None:
    """The decision's redaction map is computed from the field paths; a body whose paths do
    not carry them would go out unredacted, so the transport blocks it (PD-18)."""
    rig = Rig("hybrid")
    recorder = Recorder()
    body = json.dumps({"messages": [{"role": "user", "content": "internal remark"}]}).encode()
    async with _client(rig, recorder) as client:
        with _ctx(external(field_paths=["item.note"])), pytest.raises(EgressBlocked) as info:
            await client.post(URL, content=body)
    assert (info.value.decision.rule_id, info.value.decision.decision) == ("PD-18", "block")
    assert recorder.requests == []
    assert [r.decision for r, _ in rig.log.rows] == ["redact", "block"]


@pytest.mark.asyncio
@pytest.mark.parametrize("kwargs", [{"proxy": "http://proxy.syn.test:3128"}, {"mounts": {}}])
async def test_client_refuses_kwargs_that_mount_another_transport(kwargs: dict[str, Any]) -> None:
    with pytest.raises(TypeError):
        _client(Rig(), Recorder(), **kwargs)


@pytest.mark.asyncio
@pytest.mark.parametrize("query", [f"k={SECRET}", "k=" + SECRET.replace("-", "%2D")])
async def test_outbound_scan_covers_the_url_query(query: str) -> None:
    rig = Rig("hybrid")
    recorder = Recorder()
    async with _client(rig, recorder) as client:
        with _ctx(external()), pytest.raises(EgressBlocked) as info:
            await client.get(f"{URL}?{query}")
    assert info.value.decision.rule_id == "PD-7"
    assert recorder.requests == []


@pytest.mark.asyncio
@pytest.mark.parametrize("tail", [SECRET, SECRET.replace("-", "%2D")])
async def test_outbound_scan_covers_the_url_path(tail: str) -> None:
    rig = Rig("hybrid")
    recorder = Recorder()
    async with _client(rig, recorder) as client:
        with _ctx(external()), pytest.raises(EgressBlocked) as info:
            await client.get(f"https://generativelanguage.googleapis.com/v1beta/openai/{tail}")
    assert info.value.decision.rule_id == "PD-7"
    assert recorder.requests == []
