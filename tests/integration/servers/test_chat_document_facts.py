"""A chat turn reads the documents' values before any specialist runs, checks them in code, and
states nothing about time that no document states. Synthetic documents only."""

from __future__ import annotations

import asyncio
import json
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest

from amber.core.contract.envelope import Access
from amber.core.contract.registries import RoleAlias
from amber.core.coordinator.chat import stream_chat
from amber.core.coordinator.checks import drop_unsupported_durations
from amber.core.coordinator.facts import Document, DocumentFacts, Fact, Spec, read_facts
from amber.core.coordinator.leads import vendor_queries
from amber.core.llm import gemini_search
from tests.integration.servers.test_chat_orchestration import (
    _auth,  # pyright: ignore[reportPrivateUsage]
    _make_app,  # pyright: ignore[reportPrivateUsage]
    _pdf_bytes,  # pyright: ignore[reportPrivateUsage]
    _sse_frames,  # pyright: ignore[reportPrivateUsage]
)
from tests.unit.llm.helpers import ENV, standard_models

SPEC = [
    "SECTION 26 12 19",
    "Pad-mounted liquid-filled transformer",
    "Insulating fluid shall be FR-3 natural ester.",
    "Windings shall be copper.",
    "Acceptable manufacturers: SYN-Alpha Electric.",
]
QUOTE = [
    "QUOTATION SYN-10 from SYN-Beta Power",
    "Date: 03-04-20",
    "Delivery: Austin, TX",
    "Qty 1  1500 kVA transformer  Total USD $90,000.00",
    "These Transformers are filled with mineral oil and have copper windings.",
    "This quote is valid for 30 days.",
    "Pricing is good for 10 days.",
    "Tax (TX) Exempt",
    "Sales tax, if applicable, may be added.",
    "Ships from stock in 3-4 business days.",
]


def _said(value: str, quote: str, **extra: Any) -> dict[str, Any]:
    return {"value": value, "page": 1, "quote": quote, **extra}


SPEC_READ = {
    "equipment": _said("pad-mounted liquid-filled transformer", SPEC[1]),
    "requirements": [
        _said("FR-3 natural ester", SPEC[2], parameter="insulating fluid"),
        _said("copper", SPEC[3], parameter="winding material"),
        _said("2500 kVA", "a quote that is not in the document", parameter="kVA rating"),
    ],
    "manufacturers": [_said("SYN-Alpha Electric", SPEC[4])],
}
QUOTE_READ = {
    "company": _said("SYN-Beta Power", QUOTE[0]),
    "values": [
        _said("mineral oil", QUOTE[4], parameter="insulating fluid", matches_requirement="no"),
        _said("copper", QUOTE[4], parameter="winding material", matches_requirement="yes"),
    ],
    "rating": _said("1500 kVA", QUOTE[3]),
    "quantity": _said("1", QUOTE[3]),
    "plural_references": [_said("Transformers", QUOTE[4])],
    "ship_to": _said("Austin, TX", QUOTE[2], state_code="TX", country_code="US"),
    "currency": _said("USD", QUOTE[3]),
    "quote_date": _said("2020-03-04", QUOTE[1]),
    "validity": [_said("30", QUOTE[5]), _said("10", QUOTE[6])],
    "tax": [
        _said("exempt", QUOTE[7], meaning="exempt"),
        _said("may be added", QUOTE[8], meaning="may_be_added"),
    ],
    "lead_times": [_said("3-4 business days", QUOTE[9])],
}
MODEL_ANSWER = (
    "No offer meets the specification. Stock units take 1-6 weeks and a new build takes "
    "40-90+ weeks. The vendor says 3-4 business days."
)


def _completion(model: str, content: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "c1",
            "model": model,
            "object": "chat.completion",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 5, "completion_tokens": 2},
        },
    )


def _handler(request: httpx.Request) -> httpx.Response:
    payload = json.loads(request.content.decode("utf-8"))
    model = str(payload.get("model") or "")
    if payload.get("stream"):
        event = {
            "id": "s",
            "model": model,
            "object": "chat.completion.chunk",
            "choices": [{"index": 0, "delta": {"content": MODEL_ANSWER}, "finish_reason": "stop"}],
        }
        body = f"data: {json.dumps(event)}\n\ndata: [DONE]\n\n"
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)
    asked = json.dumps(payload.get("messages") or [])
    if "This is the project specification" in asked:
        return _completion(model, json.dumps(SPEC_READ))
    if "This describes something offered" in asked:
        return _completion(model, json.dumps(QUOTE_READ))
    return _completion(model, "{}")


@pytest.mark.asyncio
async def test_documents_are_read_checked_and_drive_the_specialists(tmp_path: Path) -> None:
    client, wiring, _coord = await _make_app(tmp_path, _handler)
    try:
        ids: list[str] = []
        for name, lines in (("spec.pdf", SPEC), ("quote.pdf", QUOTE)):
            up = await client.post(
                "/v1/documents",
                files={"file": (name, _pdf_bytes(lines), "application/pdf")},
                headers=_auth(),
            )
            ids.append(up.json()["document_id"])
        resp = await client.post(
            "/v1/chat",
            json={"prompt": "Which offer should we buy?", "document_ids": ids, "size": "medium"},
            headers=_auth(),
        )
        frames = _sse_frames(resp.text)

        ran = {p["specialist"] for ev, p in frames if ev == "chat.run" and "specialist" in p}
        assert {"bid_leveling", "lead_time_prediction", "vendor_discovery"} <= ran
        assert not [p for ev, p in frames if ev == "chat.tool" and "Not run" in p.get("detail", "")]

        answer = "".join(p["delta"] for ev, p in frames if ev == "chat.delta")
        assert "has expired" in answer
        assert "30-day period ended 2020-04-03" in answer
        assert "10-day period ended 2020-03-14" in answer
        assert "two different validity periods" in answer
        assert "refers to “Transformers”" in answer
        assert "contradicts itself on tax" in answer
        assert "DOE efficiency" in answer
        assert "does not state the kVA rating" in answer
        assert "2500 kVA" not in answer  # its quote is not in the specification
        assert "cost or lead-time effect" in answer
        assert "mineral oil" in answer
        assert "Cannot be determined from the documents" in answer
        assert "1-6 weeks" not in answer
        assert "40-90" not in answer
        assert "3-4 business days" in answer
        assert "no live web search" in answer or "SYN-Alpha Electric" in answer
        assert "[[ART-" in answer
    finally:
        await client.aclose()
        await wiring._store.stop()  # pyright: ignore[reportPrivateUsage]
        wiring._store.close()  # pyright: ignore[reportPrivateUsage]


@pytest.mark.asyncio
async def test_a_value_needs_its_quote_and_its_numbers_in_the_document() -> None:
    doc = Document("D1", "quote", "q", ("Qty 2 units. Dated March 5, 2026.",))

    async def chat(_messages: list[dict[str, Any]], model: type[Any]) -> Any:
        return model.model_validate(
            {
                "quantity": _said("7", "Qty 2 units."),
                "quote_date": _said("2026-05-03", "Dated March 5, 2026."),
                "company": _said("SYN-Nobody", "made by SYN-Nobody"),
            }
        )

    facts = await read_facts([doc], chat)
    (offer,) = facts.offers
    assert offer.quantity is None
    assert offer.company is None
    assert offer.quote_date is not None
    assert offer.quote_date.value == date(2026, 3, 5).isoformat()


def test_only_time_periods_the_documents_state_survive() -> None:
    kept = drop_unsupported_durations(
        "Ships in 3-4 business days; valid thirty (30) days; builds take 40 to 90 weeks.",
        ["From stock, 3-4 business days.", "valid for 30 days"],
    )
    assert "3-4 business days" in kept
    assert "(30) days" in kept
    assert "90" not in kept
    assert "[time not stated in any document]" in kept


@pytest.mark.asyncio
async def test_a_pdf_web_source_is_read_as_text(monkeypatch: pytest.MonkeyPatch) -> None:
    async def public(_host: str, _port: int) -> list[str]:
        return ["93.184.215.14"]

    monkeypatch.setattr(gemini_search, "_resolve_host", public)
    pdf = _pdf_bytes(["SYN datasheet", "Rated 1500 kVA, mineral oil"])
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "oem.example.com":
            return httpx.Response(200, headers={"content-type": "application/pdf"}, content=pdf)
        asked.append(request.content.decode("utf-8"))
        return _completion("m", "1500 kVA")

    client = gemini_search.GeminiSearchClient(
        lambda _caller, _purpose: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        environ=ENV,
    )
    entry = (
        standard_models()
        .profiles["cloud"][RoleAlias.MID]
        .model_copy(update={"provider": "byok:openai", "api_key_env": "AMBER_ALPHA_KEY"})
    )
    out = await client.read_urls(entry, ["https://oem.example.com/x.pdf"], "rating?", environ=ENV)
    (source,) = out.sources
    assert "Rated 1500 kVA, mineral oil" in source.text
    assert "Rated 1500 kVA" in asked[0]


@pytest.mark.asyncio
async def test_a_model_outage_keeps_the_checks_done_in_code(tmp_path: Path) -> None:
    def verdict_model_down(request: httpx.Request) -> httpx.Response:
        if json.loads(request.content.decode("utf-8")).get("stream"):
            return httpx.Response(502, json={"error": {"message": "pool in cooldown"}})
        return _handler(request)

    client, wiring, _coord = await _make_app(tmp_path, verdict_model_down)
    try:
        ids: list[str] = []
        for name, lines in (("spec.pdf", SPEC), ("quote.pdf", QUOTE)):
            up = await client.post(
                "/v1/documents",
                files={"file": (name, _pdf_bytes(lines), "application/pdf")},
                headers=_auth(),
            )
            ids.append(up.json()["document_id"])
        resp = await client.post(
            "/v1/chat",
            json={"prompt": "Which offer?", "document_ids": ids, "size": "small"},
            headers=_auth(),
        )
        frames = _sse_frames(resp.text)
        answer = "".join(p["delta"] for ev, p in frames if ev == "chat.delta")
        assert "model that writes it is unavailable" in answer
        assert "has expired" in answer
        assert any(ev == "chat.error" for ev, _p in frames)
    finally:
        await client.aclose()
        await wiring._store.stop()  # pyright: ignore[reportPrivateUsage]
        wiring._store.close()  # pyright: ignore[reportPrivateUsage]


def test_search_words_come_from_a_fixed_list() -> None:
    spec = Spec(
        "D1",
        "spec.pdf",
        equipment=Fact("SYN-Hospital pad-mounted liquid-filled transformer", "D1", 1, "q"),
        requirements={"fluid": Fact("FR-3 natural ester at $90,000", "D1", 1, "q")},
    )
    queries = vendor_queries(
        DocumentFacts(specs=[spec]),
        {"rating_value": 1500, "rating_unit": "kVA", "region": {"iso_3166_2": "US-OH"}},
    )
    base = "pad-mounted liquid-filled transformer FR3 natural ester 1500 kVA"
    assert queries == (f"{base} manufacturer", f"{base} supplier Ohio")


@pytest.mark.asyncio
async def test_a_web_search_lists_only_companies_written_in_a_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(ENV, "TINYFISH_API_KEY", "syn-search-key")
    asked: list[str] = []

    def with_search(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.search.tinyfish.ai":
            assert request.headers["X-API-Key"] == "syn-search-key"
            asked.append(request.url.params["query"])
            row = {
                "title": "SYN-Delta Transformers | pad mount",
                "url": "https://syn-delta.example.com/pad",
                "snippet": "SYN-Delta Transformers builds natural ester units.",
            }
            return httpx.Response(200, json={"results": [row]})
        body = json.loads(request.content.decode("utf-8"))
        if "public web search results" in json.dumps(body.get("messages")):
            names = [
                {"name": "SYN-Delta Transformers", "result": 1},
                {"name": "SYN-Invented Power", "result": 1},
            ]
            return _completion(str(body["model"]), json.dumps({"companies": names}))
        return _handler(request)

    client, wiring, _coord = await _make_app(tmp_path, with_search)
    try:
        ids: list[str] = []
        for name, lines in (("spec.pdf", SPEC), ("quote.pdf", QUOTE)):
            up = await client.post(
                "/v1/documents",
                files={"file": (name, _pdf_bytes(lines), "application/pdf")},
                headers=_auth(),
            )
            ids.append(up.json()["document_id"])
        resp = await client.post(
            "/v1/chat",
            json={"prompt": "Who else sells this?", "document_ids": ids, "size": "small"},
            headers=_auth(),
        )
        answer = "".join(p["delta"] for ev, p in _sse_frames(resp.text) if ev == "chat.delta")
        assert "SYN-Delta Transformers: [" in answer
        assert "(https://syn-delta.example.com/pad)" in answer
        assert "SYN-Invented Power" not in answer
        assert "not checked" in answer
        assert len(asked) == 2
        assert not [q for q in asked if "SYN-" in q or "$" in q]
    finally:
        await client.aclose()
        await wiring._store.stop()  # pyright: ignore[reportPrivateUsage]
        wiring._store.close()  # pyright: ignore[reportPrivateUsage]


def test_elapsed_time_is_dropped_without_breaking_the_sentence() -> None:
    answer = (
        "The quote is dated 2026-02-12, making it roughly 9 months expired. It expired by about "
        "10 months ago. Ready in 6 weeks."
    )
    assert drop_unsupported_durations(answer, []) == (
        "The quote is dated 2026-02-12, making it expired. It expired. "
        "Ready in [time not stated in any document]."
    )


@pytest.mark.asyncio
async def test_a_written_delivery_line_is_read_even_when_the_model_misses_it() -> None:
    quote = Document("D1", "quote", "q", ("Page one.", "Ship to: Austin, TX 78701"))
    other = Document("D2", "quote", "r", ("Delivered in a crate, OR collected.",))

    async def chat(_messages: list[dict[str, Any]], model: type[Any]) -> Any:
        return model.model_validate({})

    facts = await read_facts([quote, other], chat)
    ship = {o.document_id: o.ship_to for o in facts.offers}
    assert ship["D2"] is None
    found = ship["D1"]
    assert found is not None
    assert (found.value, found.page) == ("US-TX", 2)


async def _upload(client: httpx.AsyncClient) -> list[str]:
    ids: list[str] = []
    for name, lines in (("spec.pdf", SPEC), ("quote.pdf", QUOTE)):
        up = await client.post(
            "/v1/documents",
            files={"file": (name, _pdf_bytes(lines), "application/pdf")},
            headers=_auth(),
        )
        ids.append(up.json()["document_id"])
    return ids


@pytest.mark.asyncio
async def test_a_follow_up_is_answered_from_the_conversation_without_running_again(
    tmp_path: Path,
) -> None:
    client, wiring, _coord = await _make_app(tmp_path, _handler)
    try:
        ids = await _upload(client)
        asked = {"prompt": "Which offer should we buy?", "document_ids": ids, "size": "medium"}
        first = _sse_frames((await client.post("/v1/chat", json=asked, headers=_auth())).text)
        (section,) = [p for ev, p in first if ev == "chat.section"]
        assert "mineral oil" in section["markdown"]
        assert "Sources used" not in section["markdown"]
        names = [ev for ev, _p in first]
        assert names.index("chat.section") < names.index("chat.run")

        follow_up = {
            "prompt": "Why can the lead time not be determined?",
            "document_ids": ids,
            "reviewed_document_ids": ids,
            "history": [
                {"role": "user", "content": asked["prompt"]},
                {"role": "assistant", "content": "The vendor says 3-4 business days."},
            ],
            "size": "medium",
        }
        again = _sse_frames((await client.post("/v1/chat", json=follow_up, headers=_auth())).text)
        assert not [p for ev, p in again if ev in ("chat.run", "chat.tool", "chat.section")]
        answer = "".join(p["delta"] for ev, p in again if ev == "chat.delta")
        assert "3-4 business days" in answer
        assert "Sources used" not in answer
        assert next(p for ev, p in again if ev == "chat.done")["status"] == "ok"
    finally:
        await client.aclose()
        await wiring._store.stop()  # pyright: ignore[reportPrivateUsage]
        wiring._store.close()  # pyright: ignore[reportPrivateUsage]


@pytest.mark.asyncio
async def test_closing_the_stream_stops_the_specialist_runs(tmp_path: Path) -> None:
    waiting = asyncio.Event()

    async def slow(request: httpx.Request) -> httpx.Response:
        response = _handler(request)
        if json.loads(request.content).get("stream") or response.content.count(b"requirements"):
            return response
        if b"This describes something offered" in request.content:
            return response
        waiting.set()
        await asyncio.sleep(60)  # a specialist's model call that never comes back in time
        return response

    client, wiring, coord = await _make_app(tmp_path, slow)
    try:
        ids = await _upload(client)
        stream = stream_chat(
            coord,
            access=Access(roles=["caller"], price_view=True),
            prompt="Which offer should we buy?",
            document_ids=ids,
        )
        async for frame in stream:
            if frame.startswith("event: chat.run"):
                break
        await asyncio.wait_for(waiting.wait(), timeout=20)
        runs = set(coord._bg_tasks)  # pyright: ignore[reportPrivateUsage]
        assert runs
        await stream.aclose()  # pyright: ignore[reportUnknownMemberType, reportAttributeAccessIssue]
        done, still = await asyncio.wait(runs, timeout=5)
        assert not still
        assert any(t.cancelled() for t in done)
    finally:
        await client.aclose()
        await wiring._store.stop()  # pyright: ignore[reportPrivateUsage]
        wiring._store.close()  # pyright: ignore[reportPrivateUsage]
