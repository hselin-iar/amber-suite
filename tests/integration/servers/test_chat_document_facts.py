"""A chat turn reads the documents' values before any specialist runs, checks them in code, and
states nothing about time that no document states. Synthetic documents only."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest

from amber.core.contract.envelope import Access
from amber.core.contract.registries import RoleAlias
from amber.core.contract.tasks.bid_leveling import LevelBidsTask
from amber.core.coordinator.chat import (
    MissingInputs,
    _default_task_for,  # pyright: ignore[reportPrivateUsage]
    stream_chat,
)
from amber.core.coordinator.checks import (
    comparison_table,
    drop_unsupported_durations,
    find_flags,
    report,
    time_until,
)
from amber.core.coordinator.facts import (
    Document,
    DocumentFacts,
    Fact,
    Offer,
    Spec,
    read_facts,
)
from amber.core.coordinator.leads import hard_requirements, vendor_queries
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
    "Furnish a pad-mounted liquid-filled transformer filled with natural ester to DOE 10 CFR 431.",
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
    "standards": [_said("DOE 10 CFR 431", SPEC[5])],
    "search_terms": "pad-mounted liquid-filled transformer natural ester",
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
        assert "DOE 10 CFR 431" in answer  # required, and no offer mentions it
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
    assert "time not stated" not in kept


@pytest.mark.asyncio
@pytest.mark.parametrize("source_only", [False, True])
async def test_a_pdf_web_source_is_read_as_text(
    monkeypatch: pytest.MonkeyPatch, source_only: bool
) -> None:
    async def public(_host: str, _port: int) -> list[str]:
        return ["93.184.215.14"]

    monkeypatch.setattr(gemini_search, "_resolve_host", public)
    pdf = _pdf_bytes(["SYN datasheet", "Rated 1500 kVA, mineral oil"])
    asked: list[str] = []
    fetched: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "oem.example.com":
            fetched.append(str(request.url))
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
    out = await client.read_urls(
        entry, ["https://oem.example.com/x.pdf"], "rating?", environ=ENV, source_only=source_only
    )
    (source,) = out.sources
    assert "Rated 1500 kVA, mineral oil" in source.text
    assert fetched == ["https://oem.example.com/x.pdf"]
    if source_only:
        assert not asked
        assert out.tokens_in == out.tokens_out == 0
    else:
        assert len(asked) == 1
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


async def _spec_facts(lines: list[str], read: dict[str, Any]) -> DocumentFacts:
    async def chat(messages: list[dict[str, Any]], model: type[Any]) -> Any:
        return model.model_validate(read)

    return await read_facts([Document("D1", "spec", "spec.pdf", ("\n".join(lines),))], chat)


@pytest.mark.parametrize(
    ("lines", "asked", "sent"),
    [
        (
            ["SYN-Hospital FIRE PUMP", "Furnish one electric fire pump, 1500 gpm, $90,000."],
            "SYN-Hospital electric fire pump 1500 $90,000 Springfield",
            "electric fire pump",
        ),
        (
            ["Passenger elevators", "Each passenger elevator shall be a traction elevator."],
            "traction passenger elevator",
            "traction passenger elevator",
        ),
        (
            ["Roofing at SYN-Tower", "Install a TPO roofing membrane."],
            "TPO roofing membrane for SYN-Tower",
            "TPO roofing membrane",
        ),
    ],
)
@pytest.mark.asyncio
async def test_any_product_is_searched_in_the_words_its_specification_uses(
    lines: list[str], asked: str, sent: str
) -> None:
    facts = await _spec_facts(lines, {"search_terms": asked})
    assert vendor_queries(facts, {})[0] == f"{sent} manufacturer"


@pytest.mark.asyncio
async def test_buyer_hard_requirements_override_matching_spec_parameters() -> None:
    doc = Document("D1", "spec", "spec", ("Voltage is 208 V. Frequency is 60 Hz.",))

    async def chat(messages: list[dict[str, Any]], model: type[Any]) -> Any:
        if "This is not a document" in messages[-1]["content"]:
            assert "Specification parameter names: frequency, voltage" in messages[-1]["content"]
            return model.model_validate(
                {
                    "requirements": [_said("480 V", "We need 480 V.", parameter="voltage")],
                }
            )
        return model.model_validate(
            {
                "requirements": [
                    _said("208 V", "Voltage is 208 V.", parameter="voltage"),
                    _said("60 Hz", "Frequency is 60 Hz.", parameter="frequency"),
                ],
            }
        )

    requirements = hard_requirements(await read_facts([doc], chat, question="We need 480 V."))
    assert {name: fact.value for name, fact in requirements.items()} == {
        "voltage": "480 V",
        "frequency": "60 Hz",
    }


def test_search_adds_the_rating_and_the_state_to_the_words() -> None:
    spec = Spec("D1", "s", search_terms="traction elevator")
    queries = vendor_queries(
        DocumentFacts(specs=[spec]),
        {"rating_value": 75, "rating_unit": "kW", "region": {"iso_3166_2": "US-OH"}},
    )
    assert queries == (
        "traction elevator 75 kW manufacturer",
        "traction elevator 75 kW supplier Ohio",
    )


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
                "snippet": (
                    "SYN-Delta Transformers: 1500 kVA, FR-3 natural ester, copper, DOE 10 CFR 431. "
                    "Delivery in 4 weeks."
                ),
            }
            mismatch = {
                "title": "SYN-Incompatible Transformers",
                "url": "https://incompatible.example.com/item",
                "snippet": (
                    "SYN-Incompatible Transformers: 1000 kVA, FR-3 natural ester, copper, "
                    "DOE 10 CFR 431. Delivery in 6 weeks."
                ),
            }
            missing = {
                "title": "SYN-Unspecified Transformers",
                "url": "https://unspecified.example.com/item",
                "snippet": "SYN-Unspecified: 1500 kVA and copper. Delivery in 8 weeks.",
            }
            return httpx.Response(200, json={"results": [row, mismatch, missing]})
        body = json.loads(request.content.decode("utf-8"))
        if "This is not a document" in json.dumps(body.get("messages")):
            return _completion(
                str(body["model"]),
                json.dumps({"rating": _said("1500 kVA", "We need 1500 kVA.")}),
            )
        if "Check hard requirements" in json.dumps(body.get("messages")):
            offered = [
                ("capacity", "1500 kVA"),
                ("insulating fluid", "FR-3 natural ester"),
                ("winding material", "copper"),
                ("standard DOE 10 CFR 431", "DOE 10 CFR 431"),
            ]

            def matches(pairs: list[tuple[str, str]]) -> list[dict[str, str]]:
                return [
                    {
                        "parameter": parameter,
                        "value": value,
                        "quote": value,
                        "matches_requirement": "yes",
                    }
                    for parameter, value in pairs
                ]

            screened = [
                {"result": 1, "values": matches(offered)},
                {"result": 2, "values": matches([("capacity", "1000 kVA"), *offered[1:]])},
                {"result": 3, "values": matches(offered)},
            ]
            return _completion(str(body["model"]), json.dumps({"candidates": screened}))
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
            json={
                "prompt": "We need 1500 kVA. Who else sells this?",
                "document_ids": ids,
                "size": "small",
            },
            headers=_auth(),
        )
        answer = "".join(p["delta"] for ev, p in _sse_frames(resp.text) if ev == "chat.delta")
        assert "SYN-Delta Transformers: [" in answer
        assert "(https://syn-delta.example.com/pad)" in answer
        assert "SYN-Invented Power" not in answer
        assert "not checked" in answer
        assert "Delivery in 4 weeks" in answer
        assert "incompatible.example.com" not in answer
        assert "unspecified.example.com" not in answer
        assert "Delivery in 6 weeks" not in answer
        assert "Delivery in 8 weeks" not in answer
        assert len(asked) == 3  # two for makers, one for published lead times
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
        "The quote is dated 2026-02-12, making it expired. It expired."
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
        if b"what the buyer typed" in request.content:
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


def test_an_unstated_period_never_leaves_a_placeholder_behind() -> None:
    answer = (
        "- The quote is old. Today is nearly 3 months later. Ask for a new one.\n"
        "- Delivery takes 12 weeks.\n"
        "| item | 8 weeks | meets |"
    )
    assert drop_unsupported_durations(answer, []) == (
        "- The quote is old. Ask for a new one.\n| item | not stated | meets |"
    )


def test_equipment_outside_the_modelled_classes_is_other_not_missing() -> None:
    docs = {
        "S": {"document_id": "S", "doc_type": "spec", "project_id": "P", "scope_id": "A"},
        "V": {"document_id": "V", "doc_type": "vendor_sheet", "project_id": "P", "scope_id": "A"},
    }
    texts = {"S": "Section 23 52 16\nCondensing boilers", "V": "SYN boiler submittal"}
    args = {"equipment_name": "condensing boilers"}
    task, _ = _default_task_for(
        "spec_submittal_compliance", ["S", "V"], args, docs, doc_texts=texts
    )
    assert task["equipment_class"] == "other"
    with pytest.raises(MissingInputs):  # nothing names the equipment: still not guessed
        _default_task_for("spec_submittal_compliance", ["S", "V"], {}, docs, doc_texts=texts)


def test_neighbouring_equipment_in_the_text_does_not_reclassify_what_is_bought() -> None:
    docs = {
        "S": {"document_id": "S", "doc_type": "spec", "project_id": "P", "scope_id": "A"},
        "V": {"document_id": "V", "doc_type": "vendor_sheet", "project_id": "P", "scope_id": "A"},
    }
    texts = {"S": "Section 23 52 16\n" + "x" * 400 + "\nInterlock with the chiller.", "V": "SYN"}
    for named, expected in (("condensing boiler", "other"), ("diesel fire pump", "other")):
        task, _ = _default_task_for(
            "spec_submittal_compliance",
            ["S", "V"],
            {"equipment_name": named},
            docs,
            doc_texts=texts,
        )
        assert task["equipment_class"] == expected
    texts["S"] = "SECTION 26 23 00\nLow-voltage switchgear"
    task, _ = _default_task_for(
        "spec_submittal_compliance",
        ["S", "V"],
        {"equipment_name": "switchgear"},
        docs,
        doc_texts=texts,
    )
    assert task["equipment_class"] == "switchgear_lv"


def test_required_standards_and_sizes_are_checked_for_any_equipment() -> None:
    spec = Spec(
        "S",
        "spec.pdf",
        equipment=Fact("electric fire pump", "S", 1, "q"),
        standards=[Fact("NFPA 20", "S", 1, "q"), Fact("UL 448", "S", 1, "q")],
    )
    offer = Offer("Q", "quote", "quote.pdf", rating=Fact("1500 gpm", "Q", 1, "q"))
    texts = {"S": "Furnish a fire pump.", "Q": "Listed to UL-448. 1500 gpm."}
    found = [f.text for f in find_flags(DocumentFacts([spec], [offer]), texts, date(2026, 1, 1))]
    (standards,) = [t for t in found if "standards" in t]
    assert "NFPA 20" in standards
    assert "UL 448" not in standards
    assert [t for t in found if "does not state the gpm" in t]


def test_nothing_is_assumed_about_a_transformer_the_specification_does_not_say() -> None:
    spec = Spec("S", "spec.pdf", equipment=Fact("pad-mounted transformer", "S", 1, "q"))
    facts = DocumentFacts([spec], [Offer("Q", "quote", "quote.pdf")])
    found = find_flags(facts, {"S": "x", "Q": "a transformer"}, date(2026, 1, 1))
    assert not [f for f in found if "DOE" in f.text]


@pytest.mark.parametrize(
    ("said", "rating"),
    [
        ("500 tons of refrigeration", (500, "ton_refrigeration")),
        ("4,000 A main breaker", (4000, "A")),
        ("5 ton hoist", (5, "ton")),  # a lifting ton is not a ton of refrigeration
        ("2,000 MBH input", (2000, "MBH")),
        ("1500 gpm", (1500, "gpm")),
        ("1.5 MMBtu/h", (1.5, "MMBtu/h")),
        ("750 to 2,000 gpm", None),
        ("2 million BTU", None),
        ("3 phase", None),
    ],
)
@pytest.mark.asyncio
async def test_an_offered_size_is_read_in_every_unit_a_specialist_takes(
    said: str, rating: tuple[float, str] | None
) -> None:
    async def chat(messages: list[dict[str, Any]], model: type[Any]) -> Any:
        if "rating" not in model.model_fields:
            return model.model_validate({})
        return model.model_validate({"rating": {"value": said, "page": 1, "quote": said}})

    facts = await read_facts([Document("Q", "quote", "quote.pdf", (said,))], chat)
    args = facts.task_args(["Q"])
    assert (
        (args["rating_value"], args["rating_unit"]) if "rating_unit" in args else None
    ) == rating


def test_offers_from_no_listed_maker_name_who_to_ask_next() -> None:
    spec = Spec("S", "spec.pdf", manufacturers=[Fact("SYN-Aer International", "S", 1, "q")])
    offer = Offer("Q", "quote", "quote.pdf")
    texts = {"S": "x", "Q": "SYN-Other boiler offered"}
    found = [f.text for f in find_flags(DocumentFacts([spec], [offer]), texts, date(2026, 1, 1))]
    (flag,) = [t for t in found if "maker the specification lists" in t]
    assert "Ask SYN-Aer International for" in flag
    texts["Q"] = "Quoting a SYN-Aer unit"
    again = find_flags(DocumentFacts([spec], [offer]), texts, date(2026, 1, 1))
    assert not [f for f in again if "maker the specification lists" in f.text]


@pytest.mark.asyncio
async def test_the_model_sees_the_table_and_published_lead_times_are_searched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(ENV, "TINYFISH_API_KEY", "syn-search-key")
    asked: list[str] = []
    planner: list[str] = []

    def with_search(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.search.tinyfish.ai":
            query = request.url.params["query"]
            asked.append(query)
            row = {
                "title": "SYN lead time notice",
                "url": "https://syn-maker.example.com/lead",
                "snippet": (
                    "New units use FR-3 natural ester, copper windings, and meet DOE 10 CFR 431. "
                    "Current lead time is 14-16 weeks for those units."
                ),
            }
            return httpx.Response(200, json={"results": [row]})
        body = json.loads(request.content.decode("utf-8"))
        if body.get("stream"):
            planner.append(json.dumps(body.get("messages")))
        elif "Check hard requirements" in json.dumps(body.get("messages")):
            values = [
                {
                    "parameter": parameter,
                    "value": value,
                    "quote": quote,
                    "matches_requirement": "yes",
                }
                for parameter, value, quote in (
                    ("insulating fluid", "FR-3 natural ester", "use FR-3 natural ester"),
                    ("winding material", "copper", "copper windings"),
                    ("standard DOE 10 CFR 431", "DOE 10 CFR 431", "meet DOE 10 CFR 431"),
                )
            ]
            screened = {"candidates": [{"result": 1, "values": values}]}
            return _completion(str(body["model"]), json.dumps(screened))
        return _handler(request)

    client, wiring, _coord = await _make_app(tmp_path, with_search)
    try:
        ids = await _upload(client)
        resp = await client.post(
            "/v1/chat",
            json={"prompt": "Which offer?", "document_ids": ids, "size": "small"},
            headers=_auth(),
        )
        answer = "".join(p["delta"] for ev, p in _sse_frames(resp.text) if ev == "chat.delta")
        assert [q for q in asked if q.endswith("lead time")]
        assert "14-16 weeks" in answer
        assert "not a quote for your order" in answer
        assert "| insulating fluid |" in planner[0]
        assert "Your verdict must agree" in planner[0]
    finally:
        await client.aclose()
        await wiring._store.stop()  # pyright: ignore[reportPrivateUsage]
        wiring._store.close()  # pyright: ignore[reportPrivateUsage]


def test_a_boiler_rated_in_mbh_can_be_levelled() -> None:
    docs = {
        "S": {"document_id": "S", "doc_type": "spec", "project_id": "P", "scope_id": "P"},
        "Q": {"document_id": "Q", "doc_type": "quote", "project_id": "P", "scope_id": "B"},
    }
    args = {
        "equipment_name": "condensing boiler",
        "rating_value": 2000,
        "rating_unit": "MBH",
        "quantity": 3,
        "region": {"country": "US", "iso_3166_2": "US-TX"},
        "bid_date": "2026-01-05",
        "currency": "USD",
    }
    task, _ = _default_task_for(
        "bid_leveling", ["S", "Q"], args, docs, doc_texts={"S": "SECTION 23 52 16", "Q": "x"}
    )
    assert task["item"]["rating"] == {"value": 2000, "unit": "MBH"}
    assert LevelBidsTask.model_validate(task).item.rating.unit == "MBH"


def test_dropping_a_period_never_leaves_a_heading_with_nothing_under_it() -> None:
    answer = (
        "### Verdict\n\n**No.** Neither fits: only 9 weeks remain.\n\n"
        "### Reasons\n\n**Too late; only 9 weeks remain.**\n\n---\n\n### Next\n- Ask again."
    )
    kept = drop_unsupported_durations(answer, [])
    assert "### Verdict\n\n**No.** Neither fits: only [period not in the documents]" in kept
    assert "### Reasons\n\n**Too late; only [period not in the documents] remain.**" in kept
    assert "9 weeks" not in kept


def test_the_time_left_to_a_stated_date_is_counted_by_code() -> None:
    lines = time_until(
        ["Required on site by 2027-02-11. Issued 2026-11-01. Ref 2026-13-45."], date(2026, 12, 8)
    )
    assert lines == ["2027-02-11 is 65 days (about 9 weeks) from today."]
    said = drop_unsupported_durations("Only 9 weeks remain.", lines)
    assert said == "Only 9 weeks remain."


def _reader(
    spec: dict[str, Any], offer: dict[str, Any], asked: dict[str, Any] | None = None
) -> Any:
    answers = {"_SpecRead": spec, "_OfferRead": offer, "_AskedRead": asked or {}}

    async def chat(messages: list[dict[str, Any]], model: type[Any]) -> Any:
        return model.model_validate(answers[model.__name__])

    return chat


def _stated(value: str, quote: str, **extra: str) -> dict[str, Any]:
    return {"value": value, "page": 1, "quote": quote, **extra}


@pytest.mark.parametrize(
    ("required", "offered", "model_says", "verdict"),
    [
        ("154 inches maximum", "3433", "no", "unclear"),  # no unit: nothing to compare
        ("154 inches maximum", "5110 mm", "yes", "no"),
        ("154 inches maximum", "3433 mm", "no", "yes"),
        ("not less than 500 kW", "0.6 MW", "no", "yes"),
        ("minimum 625 kVA", "500 kW", "yes", "unclear"),  # different quantities
        ("480 V", "480 volts", "no", "yes"),
        ("80 percent power factor", "0.8 power factor", "yes", "yes"),
        ("Level 1", "Level 2", "no", "no"),  # no unit on either side: the reading stands
        ("480 V", "480 Volts", "no", "yes"),
        ("12 or 24V", "24 Volts DC", "yes", "yes"),  # several figures: the reading stands
        ("120/208, 60 hertz", "480 V", "no", "no"),
        ("154 inches maximum", "3433 1500 2065", "no", "unclear"),
    ],
)
@pytest.mark.asyncio
async def test_numbers_are_compared_in_their_units_by_code(
    required: str, offered: str, model_says: str, verdict: str
) -> None:
    chat = _reader(
        {"requirements": [{"parameter": "limit", **_stated(required, required)}]},
        {
            "values": [
                {
                    "parameter": "limit",
                    "matches_requirement": model_says,
                    **_stated(offered, offered),
                }
            ]
        },
    )
    facts = await read_facts(
        [Document("S", "spec", "s", (required,)), Document("Q", "quote", "q", (offered,))], chat
    )
    assert facts.offers[0].values["limit"][1] == verdict


@pytest.mark.asyncio
async def test_only_the_size_of_the_goods_is_their_rating() -> None:
    spec = "Standby output not less than 100.0. Accept 125.0 kVA in a single step."
    chat = _reader(
        {
            "requirements": [
                {"parameter": "capacity", **_stated("not less than 100.0", spec)},
                {"parameter": "single step load", **_stated("125.0 kVA", spec)},
            ]
        },
        {"rating": _stated("500kW", "Qty 2 500kW standby generator")},
    )
    facts = await read_facts(
        [
            Document("S", "spec", "s", (spec,)),
            Document("Q", "quote", "q", ("Qty 2 500kW standby generator",)),
        ],
        chat,
    )
    args = facts.task_args(["S", "Q"])
    assert (args["rating_value"], args["rating_unit"]) == (500, "kW")
    # the offered size answers the size requirement even when the model left it out
    assert "500kW" in comparison_table(facts)


def test_an_item_nobody_read_is_not_called_unstated() -> None:
    spec = Spec("S", "s", requirements={"rated speed": Fact("1800 rpm", "S", 1, "q")})
    table = comparison_table(DocumentFacts([spec], [Offer("Q", "quote", "quote.pdf")]))
    assert "not found" in table
    assert "not stated" not in table


@pytest.mark.asyncio
async def test_a_seller_of_a_listed_make_is_not_reported_as_unlisted() -> None:
    quote = "SYN-Northline Supply offers two SYN-Genco X500 generators"
    chat = _reader(
        {"manufacturers": [_stated("SYN-Genco", "Approved maker SYN-Genco")]},
        {"company": _stated("SYN-Northline Supply", quote), "maker": _stated("SYN-Genco", quote)},
    )
    facts = await read_facts(
        [
            Document("S", "spec", "s", ("Approved maker SYN-Genco",)),
            Document("Q", "quote", "q", (quote,)),
        ],
        chat,
    )
    said = report(facts, [], {}, date(2026, 1, 1), leads=None, cite=lambda _f: "")
    assert "not on that list" not in said
    assert "SYN-Northline Supply offers SYN-Genco, which the specification lists" in said


@pytest.mark.asyncio
async def test_values_typed_in_the_question_count() -> None:
    question = "We need two 500 kW standby generators delivered to Austin, TX. Can we use this?"
    chat = _reader(
        {},
        {"quantity": _stated("1", "Qty 1")},
        {
            "quantity": _stated("2", "two 500 kW standby generators"),
            "rating": _stated("500 kW", "two 500 kW standby generators"),
            "ship_to": _stated(
                "Austin", "delivered to Austin, TX", state_code="TX", country_code="US"
            ),
        },
    )
    docs = [Document("Q", "quote", "q.pdf", ("Qty 1",))]
    facts = await read_facts(docs, chat, question=question)
    args = facts.task_args(["Q"])
    assert args["quantity"] == 2
    assert (args["rating_value"], args["rating_unit"]) == (500, "kW")
    assert args["region"] == {"iso_3166_2": "US-TX", "country": "US"}
    found = [f.text for f in find_flags(facts, {"Q": "Qty 1"}, date(2026, 1, 1))]
    assert [t for t in found if "Your question says 2" in t]


@pytest.mark.asyncio
async def test_a_value_the_question_does_not_state_is_not_taken_from_it() -> None:
    chat = _reader({}, {}, {"quantity": _stated("4", "two generators")})
    facts = await read_facts(
        [Document("Q", "quote", "q", ("x quote",))], chat, question="We need two generators."
    )
    assert "quantity" not in facts.task_args(["Q"])


@pytest.mark.asyncio
async def test_a_word_a_heading_only_capitalises_may_still_be_searched() -> None:
    spec = "DIESEL ENGINE-GENERATOR SET for SYN-Harbor. Furnish a packaged generator set."
    sheet = "SYN sheet. Runs on number 2 diesel fuel. Visit www.harbor.example"
    chat = _reader({"search_terms": "diesel generator set harbor"}, {})
    facts = await read_facts(
        [Document("S", "spec", "s", (spec,)), Document("D", "vendor_sheet", "d", (sheet,))], chat
    )
    assert facts.specs[0].search_terms == "diesel generator set"


@pytest.mark.asyncio
async def test_document_search_requires_one_named_configuration() -> None:
    from amber.core.coordinator.leads import find_leads
    from amber.core.llm.gemini_search import WebSearchOutcome, WebSource

    good = "https://maker.example.com/syn-a"
    mixed = "https://maker.example.com/models"
    one = "Maker SYN-A is rated 480 V at 60 Hz."
    separate = "Maker SYN-B is rated 480 V. Maker SYN-C is rated 60 Hz."
    calls: list[tuple[str, ...]] = []

    async def search(query: str, _max_results: int) -> WebSearchOutcome:
        return WebSearchOutcome(
            query,
            "",
            (query,),
            (WebSource("Maker", good, "480 V 60 Hz"), WebSource("Maker", mixed, "480 V 60 Hz")),
            "synthetic",
            "fixture",
        )

    async def retrieve(urls: Sequence[str]) -> dict[str, str]:
        calls.append(tuple(urls))
        return {good: one, mixed: separate}

    async def extract(_messages: list[dict[str, Any]], model: type[Any]) -> Any:
        if model.__name__ == "_Companies":
            return model.model_validate({"companies": [{"result": 1, "name": "Maker"}]})
        values = [
            {
                "parameter": "voltage",
                "value": "480 V",
                "quote": "480 V",
                "matches_requirement": "yes",
            },
            {
                "parameter": "frequency",
                "value": "60 Hz",
                "quote": "60 Hz",
                "matches_requirement": "yes",
            },
        ]
        return model.model_validate(
            {
                "candidates": [
                    {
                        "result": 1,
                        "configuration": "SYN-A",
                        "configuration_excerpt": one,
                        "values": values,
                    },
                    {
                        "result": 2,
                        "configuration": "SYN-B",
                        "configuration_excerpt": "Maker SYN-B is rated 480 V.",
                        "values": values,
                    },
                ]
            }
        )

    requirements = {
        "voltage": Fact("480 V", "D1", 1, "480 V"),
        "frequency": Fact("60 Hz", "D1", 1, "60 Hz"),
    }
    result = await find_leads(
        ("generator manufacturer", "generator supplier"),
        search,
        extract,
        (),
        requirements,
        retrieve=retrieve,
    )
    assert calls == [(good, mixed)]
    assert result.document_checked
    assert [lead.url for lead in result.vendors] == [good]
    assert result.unverified == (("Maker", mixed),)
