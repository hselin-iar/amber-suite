"""Integration tests for streaming chat, image upload/cropping, async runs, and open items."""

from __future__ import annotations

import asyncio
import io
import json
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest
from PIL import Image
from reportlab.pdfgen import canvas  # pyright: ignore[reportMissingTypeStubs]

from amber.core.contract.base import SCHEMA_VERSION
from amber.core.contract.tasks.deployment import ProfileView
from amber.core.coordinator import Coordinator
from amber.core.events import MemoryEventLog
from amber.core.llm.gateway import LLMGateway
from amber.core.wiring import ProductionRunWiring
from amber.servers.auth import ApiKeys
from amber.servers.http_app import create_app
from tests.integration.coordinator.demo import DEMO_KEY, DEMO_PRINCIPAL
from tests.integration.toy.toy import profile as toy_profile
from tests.unit.llm.helpers import ENV, standard_models


class _TestWiring(ProductionRunWiring):
    def profile(self, profile_id: str) -> ProfileView:
        _ = profile_id
        return toy_profile().model_copy(update={"id": "cloud", "flags": {"eval_mode": "pipeline"}})


def _png_bytes(width: int = 180, height: int = 120) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), (25, 110, 210)).save(buf, format="PNG")
    return buf.getvalue()


async def _make_live_test_app(
    tmp_path: Path, handler: Any
) -> tuple[httpx.AsyncClient, ProductionRunWiring, Coordinator]:
    from amber.core.store import open_store, sqlite_url

    store = await open_store(sqlite_url(tmp_path / "amber.db"))
    wiring = _TestWiring(store=store, data_dir=tmp_path / "data")
    wiring._llm = LLMGateway(  # pyright: ignore[reportPrivateUsage]
        standard_models(),
        "cloud",
        get_http_client=lambda caller, purpose: httpx.AsyncClient(
            transport=httpx.MockTransport(handler)
        ),
        environ=ENV,
    )
    coord = Coordinator(wiring, log=MemoryEventLog(), active_profile="cloud")
    app = create_app(coord, ApiKeys.from_plain({DEMO_KEY: DEMO_PRINCIPAL}))
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
    return client, wiring, coord


def _auth() -> dict[str, str]:
    return {"Authorization": f"Bearer {DEMO_KEY}"}


@pytest.mark.asyncio
async def test_upload_image_render_crop_and_open_item_control(tmp_path: Path) -> None:
    def noop_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": {"message": "unused"}})

    client, wiring, coord = await _make_live_test_app(tmp_path, noop_handler)
    try:
        png = _png_bytes()
        up = await client.post(
            "/v1/documents",
            files={"file": ("nameplate.png", png, "image/png")},
            data={"doc_type": "submittal", "project_id": "PRJ-TEST"},
            headers=_auth(),
        )
        assert up.status_code == 201, up.text
        doc = up.json()
        did = doc["document_id"]
        assert doc["pages"] == 1

        listed = (await client.get("/v1/documents", headers=_auth())).json()["documents"]
        assert any(d["document_id"] == did and d["media_type"] == "image/png" for d in listed)

        orig = await client.get(f"/v1/documents/{did}/original", headers=_auth())
        assert orig.status_code == 200
        assert orig.headers["content-type"].startswith("image/png")

        cropped = await client.get(
            f"/v1/documents/{did}/pages/1.png?bbox=10,10,50,40", headers=_auth()
        )
        assert cropped.status_code == 200
        assert cropped.headers["content-type"] == "image/png"

        # Start an async run & verify /v1/runs + answer_open_item
        req = {
            "schema_version": SCHEMA_VERSION,
            "request_id": "REQ-ASYNC-1",
            "correlation_id": "COR-ASYNC-1",
            "caller": "console",
            "project_id": "PRJ-TEST",
            "package_id": "PKG-TEST",
            "document_ids": [did],
            "jurisdiction_profile_id": "us_federal_default",
            "deployment_profile_id": "cloud",
            "mode": "OFFLINE_SNAPSHOT",
            "task": {
                "item": {"item_id": "ITM-1", "equipment_class": "ats", "quantity": 1},
                "quote_ref": {"document_id": did},
                "accept_default_milestones": True,
            },
            "options": {"response_format": "concise", "size_hint": "small"},
        }
        started = await client.post(
            "/v1/runs/start",
            json={"path": "/lead_time_prediction/check_quote", "body": req},
            headers=_auth(),
        )
        assert started.status_code == 202, started.text
        run_id = started.json()["run_id"]
        runs = (await client.get("/v1/runs", headers=_auth())).json()["runs"]
        assert any(r["run_id"] == run_id for r in runs)

        async def answer(open_item_id: str, command_id: str) -> dict[str, Any]:
            resp = await client.post(
                "/v1/controls",
                json={
                    "command_id": command_id,
                    "command": "answer_open_item",
                    "run_id": run_id,
                    "args": {"open_item_id": open_item_id, "answer": {"value": "confirmed"}},
                },
                headers=_auth(),
            )
            assert resp.status_code == 200
            return resp.json()

        known: dict[str, Any] = {}
        for _ in range(200):
            known = coord.state(run_id)["open_items"]
            if known:
                break
            await asyncio.sleep(0.02)
        assert known, "The quote check should ask for an evidenced delivery duration."
        blanks: list[dict[str, Any]] = [{}, {"value": "   "}, {"value": None, "note": []}]
        for blank in blanks:
            refused = await client.post(
                "/v1/controls",
                json={
                    "command_id": "CMD-BLANK",
                    "command": "answer_open_item",
                    "run_id": run_id,
                    "args": {"open_item_id": next(iter(known)), "answer": blank},
                },
                headers=_auth(),
            )
            assert refused.status_code == 422, blank
        assert coord.state(run_id)["open_items"][next(iter(known))]["state"] == "open"
        assert (await answer("OI-NOPE", "CMD-ANS-0"))["state"] == "rejected"
        applied = await answer(next(iter(known)), "CMD-ANS-1")
        assert applied["state"] == "applied"
        assert applied["detail"]["recomputed"] is False

        robot = create_app(
            coord, ApiKeys.from_plain({DEMO_KEY: replace(DEMO_PRINCIPAL, human=None)})
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=robot), base_url="http://testserver"
        ) as service:
            refused = await service.post(
                "/v1/controls",
                json={"command_id": "CMD-ANS-2", "command": "answer_open_item", "run_id": run_id},
                headers=_auth(),
            )
            assert refused.status_code == 403
    finally:
        await client.aclose()
        await wiring._store.stop()  # pyright: ignore[reportPrivateUsage]
        wiring._store.close()  # pyright: ignore[reportPrivateUsage]


@pytest.mark.asyncio
async def test_chat_streams_search_and_image_artifacts() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td)
        turn = {"n": 0}
        captured = {"did": "DOC-IMG"}

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith(":generateContent"):
                return httpx.Response(
                    200,
                    json={
                        "candidates": [
                            {
                                "content": {
                                    "parts": [{"text": "Caterpillar 3516C meets UL 2200 standby."}]
                                },
                                "groundingMetadata": {
                                    "webSearchQueries": ["Caterpillar 3516C UL 2200"],
                                    "groundingChunks": [
                                        {
                                            "web": {
                                                "uri": "https://example.org/cat-3516c",
                                                "title": "Cat 3516C Datasheet",
                                            }
                                        }
                                    ],
                                },
                            }
                        ],
                        "usageMetadata": {"promptTokenCount": 8, "candidatesTokenCount": 12},
                    },
                )
            turn["n"] += 1
            if turn["n"] == 1:
                events = [
                    {
                        "id": "c1",
                        "model": "alpha-strong-1",
                        "object": "chat.completion.chunk",
                        "choices": [
                            {
                                "index": 0,
                                "delta": {
                                    "role": "assistant",
                                    "tool_calls": [
                                        {
                                            "index": 0,
                                            "id": "tc1",
                                            "type": "function",
                                            "function": {
                                                "name": "search_web",
                                                "arguments": '{"query": "UL 2200 generator"}',
                                            },
                                        },
                                        {
                                            "index": 1,
                                            "id": "tc2",
                                            "type": "function",
                                            "function": {
                                                "name": "crop_evidence_image",
                                                "arguments": json.dumps(
                                                    {
                                                        "document_id": captured["did"],
                                                        "page": 1,
                                                        "caption": "Nameplate crop",
                                                    }
                                                ),
                                            },
                                        },
                                    ],
                                },
                                "finish_reason": "tool_calls",
                            }
                        ],
                        "usage": {"prompt_tokens": 10, "completion_tokens": 10},
                    }
                ]
            else:
                events = [
                    {
                        "id": "c2",
                        "model": "alpha-strong-1",
                        "object": "chat.completion.chunk",
                        "choices": [{"index": 0, "delta": {"content": "Found Cat 3516C "}}],
                    },
                    {
                        "id": "c2",
                        "model": "alpha-strong-1",
                        "object": "chat.completion.chunk",
                        "choices": [
                            {
                                "index": 0,
                                "delta": {"content": "from Google Search."},
                                "finish_reason": "stop",
                            }
                        ],
                        "usage": {"prompt_tokens": 20, "completion_tokens": 9},
                    },
                ]
            sse = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=sse)

        client, wiring, _ = await _make_live_test_app(tmp_path, handler)
        try:
            up = await client.post(
                "/v1/documents",
                files={"file": ("plate.png", _png_bytes(), "image/png")},
                data={"doc_type": "submittal", "project_id": "PRJ-TEST"},
                headers=_auth(),
            )
            assert up.status_code == 201
            did = up.json()["document_id"]
            captured["did"] = did

            resp = await client.post(
                "/v1/chat",
                json={
                    "prompt": "Inspect this nameplate and search UL 2200 alternates",
                    "document_ids": [did],
                },
                headers=_auth(),
            )
            assert resp.status_code == 200
            raw = resp.text
            assert "event: chat.artifact" in raw
            assert "event: chat.delta" in raw
            assert "Found Cat 3516C " in raw
            assert "from Google Search." in raw
            assert "event: chat.done" in raw
            # Verify served artifact PNG
            for line in raw.splitlines():
                if '"artifact_id":' in line:
                    payload = json.loads(line.removeprefix("data: ").strip())
                    aid = payload["artifact_id"]
                    art = await client.get(f"/v1/artifacts/{aid}", headers=_auth())
                    assert art.status_code == 200
                    assert art.headers["content-type"] == "image/png"
                    break
        finally:
            await client.aclose()
            await wiring._store.stop()  # pyright: ignore[reportPrivateUsage]
            wiring._store.close()  # pyright: ignore[reportPrivateUsage]


@pytest.mark.asyncio
async def test_uploads_are_restricted_and_never_served_inline_as_markup(tmp_path: Path) -> None:
    def unused(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    client, wiring, _ = await _make_live_test_app(tmp_path, unused)

    async def upload(name: str, data: bytes) -> httpx.Response:
        return await client.post("/v1/documents", files={"file": (name, data)}, headers=_auth())

    try:
        for name, data in (
            ("x.html", b"<html><script>alert(1)</script></html>"),
            ("x.svg", b"<svg xmlns='http://www.w3.org/2000/svg' onload='alert(1)'/>"),
            ("broken.pdf", b"%PDF-1.7\ngarbage"),
            ("cut.png", _png_bytes()[:40]),
        ):
            resp = await upload(name, data)
            assert resp.status_code == 400, (name, resp.text)
            assert resp.json()["code"] == "SCHEMA_INVALID"
        locked = io.BytesIO()
        canvas.Canvas(locked, encrypt="secret").save()
        resp = await upload("locked.pdf", locked.getvalue())
        assert resp.status_code == 400
        assert "password" in resp.json()["message"]
        big = await upload("big.pdf", b"%PDF-1.7\n" + b"0" * (26 * 1024 * 1024))
        assert big.status_code == 413

        xml = b'<Project xmlns="http://schemas.microsoft.com/project"><Name>S</Name></Project>'
        up = await upload("plan.xml", xml)
        assert up.status_code == 201, up.text
        got = await client.get(
            f"/v1/documents/{up.json()['document_id']}/original", headers=_auth()
        )
        assert got.headers["content-disposition"].startswith("attachment")
        assert got.headers["content-type"].split(";")[0] == "application/xml"
        assert got.headers["x-content-type-options"] == "nosniff"
        page = await client.get(
            f"/v1/documents/{up.json()['document_id']}/pages/1.png", headers=_auth()
        )
        assert page.status_code == 404
    finally:
        await client.aclose()
        await wiring._store.stop()  # pyright: ignore[reportPrivateUsage]
        wiring._store.close()  # pyright: ignore[reportPrivateUsage]
