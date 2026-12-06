from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Literal

import pytest

from amber.core.contract import Mode
from amber.core.fetch.fetch_http import HostPacer, HttpFetch
from amber.core.fetch.fetch_snapshot import load_snapshot_manifest
from amber.core.fetch.gateway import FetchedPage, FetchGateway, FetchRefused, FetchTarget
from amber.core.fetch.terms import ChannelSource, SourcePolicy
from tests.fakes.fake_fetch_gateway import FakeFetchTransport, FakeResponse, register_web
from tests.fakes.fake_fetch_receipt_repo import FakeFetchReceiptRepo

URL = "https://maker.example/sheet"
BODY = b"<a href='/spec'>Specification</a>"
CAPTURE = datetime(2026, 11, 28, tzinfo=UTC)
ROOT = Path(__file__).resolve().parents[3]


def setup(
    mode: Mode,
    *,
    allowed: bool = True,
    evaluation: bool = False,
    storage_allowed: bool | Literal["transient"] = True,
    registrar: Callable[[str, bytes, str], Awaitable[tuple[str, int]]] = register_web,
) -> tuple[FetchGateway, FakeFetchTransport]:
    time = [0.0]

    async def sleep(delay: float) -> None:
        time[0] += delay

    transport = FakeFetchTransport(
        {
            "https://maker.example/robots.txt": FakeResponse(404),
            URL: FakeResponse(200, BODY, {"content-type": "text/html"}),
        }
    )
    snapshots = load_snapshot_manifest(ROOT / "fixtures/product_discovery/c1-synthetic.yaml", ROOT)
    policy = SourcePolicy(
        host="maker.example",
        source_id="maker",
        terms_checked_at=date(2026, 11, 28),
        automation_allowed=allowed,
        storage_allowed=storage_allowed,
    )
    policy.channel_pages = (ChannelSource(url=URL, label="Sheet", region_key="test"),)
    gateway = FetchGateway(
        mode=mode,
        policies={policy.host: policy},
        snapshots=snapshots,
        ledger=FakeFetchReceiptRepo(),
        register_web=registrar,
        clock=lambda: CAPTURE,
        http=HttpFetch(
            transport.get_http_client,
            transport.call_context,
            HostPacer(1, lambda: time[0], sleep),
            caller="product_discovery",
        ),
        evaluation=evaluation,
    )
    return gateway, transport


@pytest.mark.asyncio
async def test_offline_online_envelope_shape():
    offline, offline_transport = setup("OFFLINE_SNAPSHOT")
    online, online_transport = setup("ONLINE")
    pages: list[FetchedPage] = []
    for gateway in (offline, online):
        link = gateway.channel_pages("maker", "test")[0]
        page = await gateway.fetch(
            FetchTarget(link_id=link.link_id), purpose="fetch.verify_candidate"
        )
        assert isinstance(page, FetchedPage)
        assert gateway.check_receipt(page.receipt.receipt_id).valid
        pages.append(page)
    replayed, fetched = pages
    assert replayed.model_dump().keys() == fetched.model_dump().keys()
    assert replayed.receipt.model_dump().keys() == fetched.receipt.model_dump().keys()
    assert replayed.model_dump(exclude={"receipt"}) == fetched.model_dump(exclude={"receipt"})
    assert replayed.receipt.content_hash == fetched.receipt.content_hash
    assert not offline_transport.requests
    assert online_transport.requests == ["https://maker.example/robots.txt", URL]
    assert online_transport.calls == [
        ("product_discovery", "fetch.robots", "fetch"),
        ("product_discovery", "fetch.verify_candidate", "fetch"),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(("mode", "evaluation"), [("OFFLINE_SNAPSHOT", False), ("ONLINE", True)])
async def test_search_egress_denied(mode: Mode, evaluation: bool) -> None:
    gateway, transport = setup(mode, evaluation=evaluation)
    with pytest.raises(PermissionError, match="EGRESS_DENIED"):
        await gateway.search("sheet", class_hint=None, max_results=1)
    assert not transport.requests


@pytest.mark.asyncio
async def test_fetch_refuses_before_transport():
    gateway, transport = setup("ONLINE", allowed=False)
    link = gateway.channel_pages("maker", "test")[0]
    result = await gateway.fetch(
        FetchTarget(link_id=link.link_id), purpose="fetch.verify_candidate"
    )
    assert isinstance(result, FetchRefused)
    assert result.code == "TERMS_RESTRICTED"
    assert not transport.requests


@pytest.mark.asyncio
async def test_search_snapshot_scope():
    gateway, _ = setup("OFFLINE_SNAPSHOT")
    result = await gateway.search_snapshot("Specification", source_ids=["maker"], max_results=1)
    assert result.hits[0].snapshot_page_id == "sheet"
    empty = await gateway.search_snapshot("Specification", source_ids=[], max_results=1)
    assert empty.result_count == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("automation_allowed", [True, False])
async def test_fetch_snapshot_source_matches_source_id_and_registered_url(
    automation_allowed: bool,
) -> None:
    gateway, transport = setup("ONLINE", allowed=automation_allowed)
    result = await gateway.fetch_snapshot_source("maker", url=URL)
    assert isinstance(result, FetchedPage)
    assert result.receipt.provider == "snapshot"
    assert gateway.check_receipt(result.receipt.receipt_id).valid
    for source_id, url in [("other", URL), ("maker", URL + "/other")]:
        refused = await gateway.fetch_snapshot_source(source_id, url=url)
        assert isinstance(refused, FetchRefused)
        assert refused.code == "OFFLINE_NO_SNAPSHOT"
    assert not transport.requests


@pytest.mark.asyncio
@pytest.mark.parametrize("storage_allowed", [False, "transient"])
async def test_fetch_refuses_before_registering_nonstorable_page(
    storage_allowed: bool | Literal["transient"],
) -> None:
    async def reject_registration(url: str, body: bytes, content_type: str) -> tuple[str, int]:
        pytest.fail("Non-storable response reached document registration")

    gateway, transport = setup(
        "ONLINE", storage_allowed=storage_allowed, registrar=reject_registration
    )
    link = gateway.channel_pages("maker", "test")[0]
    assert link.terms_ok
    result = await gateway.fetch(
        FetchTarget(link_id=link.link_id), purpose="fetch.verify_candidate"
    )
    assert isinstance(result, FetchRefused)
    assert result.code == "TERMS_RESTRICTED"
    assert transport.requests == ["https://maker.example/robots.txt", URL]


@pytest.mark.asyncio
async def test_brave_search_uses_search_query_purpose() -> None:
    import json

    from amber.core.fetch.search_brave import BRAVE_HOST, search_brave

    async def noop_sleep(_delay: float) -> None:
        return None

    payload = json.dumps({"web": {"results": [{"title": "Alpha", "url": "https://a.example"}]}})
    transport = FakeFetchTransport(
        {
            f"https://{BRAVE_HOST}/res/v1/web/search": FakeResponse(
                200, payload.encode("utf-8"), {"content-type": "application/json"}
            )
        }
    )
    http = HttpFetch(
        transport.get_http_client,
        transport.call_context,
        HostPacer(1, lambda: 0.0, noop_sleep),
        caller="product_discovery",
    )
    rows = await search_brave(http, "diesel generator", 1, "test-key", noop_sleep)
    assert rows == [("Alpha", "https://a.example")]
    assert transport.calls == [("product_discovery", "search.query", "search")]


def test_track_c_manifests_populate_model_fields_sent() -> None:
    from amber.deployment.manifest import load_manifests

    shipped = load_manifests(ROOT / "config" / "egress_manifests")
    for specialist_id in (
        "lead_time_prediction",
        "product_discovery",
        "vendor_discovery",
        "vendor_prequalification",
    ):
        manifest = shipped.manifests[specialist_id]
        model_entries = [entry for entry in manifest.entries if entry.purpose.startswith("llm.")]
        assert len(model_entries) == 4
        assert all(
            entry.fields_sent == ["messages.*", "response_schema", "tools.*"]
            for entry in model_entries
        )
