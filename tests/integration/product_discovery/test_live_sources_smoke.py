"""Smoke tests for C1 live providers gated on config/sources.yaml (C12)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from amber.core.fetch import FetchGateway
from amber.core.fetch.fetch_http import HostPacer, HttpFetch
from amber.core.fetch.fetch_snapshot import SnapshotRepo
from amber.core.fetch.gateway import FetchedPage, FetchRefused, FetchTarget
from amber.core.fetch.receipts import ReceiptLedger
from amber.core.fetch.search_brave import BRAVE_HOST
from amber.core.fetch.terms import ChannelSource, load_sources_policies
from tests.fakes.fake_fetch_gateway import FakeFetchTransport, FakeResponse, register_web

ROOT = Path(__file__).resolve().parents[3]
CAPTURE = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)


class _JsonResponse(FakeResponse):
    def json(self) -> object:
        return json.loads(self.content.decode("utf-8"))


@pytest.mark.asyncio
async def test_c1_live_providers_default_off_and_switch_on_only_reviewed_rows(
    tmp_path: Path,
) -> None:
    # Default checked-in config/sources.yaml keeps all unreviewed live sources off.
    default_policies = load_sources_policies(ROOT / "config/sources.yaml")
    for source_id in ("brave_search", "energystar_ups", "ul_product_iq", "ahri_directory"):
        assert source_id in default_policies.by_source
        assert not default_policies.by_source[source_id].terms_ok

    # Copy sources.yaml with reviewed rows switched on for smoke verification only.
    yaml_copy = tmp_path / "sources.yaml"
    yaml_copy.write_text(
        "\n".join(
            [
                "product_discovery:",
                "  maker_domains:",
                "    ups_static: []",
                "  sources:",
                "    energystar_ups:",
                "      terms_url: https://data.energystar.gov/terms",
                "      terms_checked_at: 2026-12-03",
                "      automation_allowed: true",
                "      storage_allowed: snapshot",
                "      benchmark_allowed: false",
                "      attribution: ENERGY STAR",
                "    brave_search:",
                "      terms_url: https://brave.com/search/api/terms",
                "      terms_checked_at: 2026-12-03",
                "      automation_allowed: true",
                "      storage_allowed: transient",
                "      benchmark_allowed: false",
                "      attribution: Brave",
                "    ul_product_iq:",
                "      terms_url: null",
                "      terms_checked_at: null",
                "      automation_allowed: false",
                "      storage_allowed: none",
                "      benchmark_allowed: false",
                "      attribution: UL Product iQ",
            ]
        ),
        encoding="utf-8",
    )
    policies = load_sources_policies(yaml_copy)
    assert policies.by_source["energystar_ups"].terms_ok
    assert policies.by_source["brave_search"].terms_ok
    assert not policies.by_source["ul_product_iq"].terms_ok

    brave_body = json.dumps(
        {"web": {"results": [{"title": "Maker UPS", "url": "https://maker.example/ups"}]}}
    ).encode()
    energystar_body = json.dumps(
        [
            {
                "pd_id": "ES-1",
                "brand_name": "Fixture",
                "model_number": "UPS-A",
                "efficiency": "0.98",
            }
        ]
    ).encode()
    transport = FakeFetchTransport(
        {
            f"https://{BRAVE_HOST}/res/v1/web/search": _JsonResponse(
                200, brave_body, {"content-type": "application/json"}
            ),
            "https://data.energystar.gov/resource/ifxy-2uty.json": _JsonResponse(
                200, energystar_body, {"content-type": "application/json"}
            ),
            "https://maker.example/robots.txt": FakeResponse(404),
            "https://maker.example/ups": FakeResponse(
                200, b"<html><body>UPS Datasheet</body></html>", {"content-type": "text/html"}
            ),
        }
    )
    policies_by_host = dict(policies.by_host)
    policies_by_host["maker.example"] = default_policies.by_source["brave_search"].model_copy(
        update={
            "host": "maker.example",
            "source_id": "maker_site",
            "terms_checked_at": CAPTURE.date(),
            "automation_allowed": True,
            "storage_allowed": True,
            "channel_pages": (
                ChannelSource(url="https://maker.example/ups", label="UPS", region_key="us"),
            ),
        }
    )
    policies_by_host["iq.ul.com"] = policies.by_source["ul_product_iq"].model_copy(
        update={
            "host": "iq.ul.com",
            "channel_pages": (
                ChannelSource(url="https://iq.ul.com/ups", label="UL", region_key="us"),
            ),
        }
    )

    online = FetchGateway(
        mode="ONLINE",
        policies=policies_by_host,
        source_policies=policies.by_source,
        snapshots=SnapshotRepo(),
        ledger=ReceiptLedger(),
        register_web=register_web,
        clock=lambda: CAPTURE,
        http=HttpFetch(
            transport.get_http_client,
            transport.call_context,
            HostPacer(1, lambda: 0.0, AsyncMock()),
            caller="product_discovery",
        ),
        brave_api_key="synthetic-test-key",
    )

    search_res = await online.search("ups", class_hint="ups_static", max_results=1)
    assert search_res.result_count == 1
    page = await online.fetch(
        FetchTarget(hit_id=search_res.hits[0].hit_id), purpose="verify_candidate"
    )
    assert isinstance(page, FetchedPage)
    es_rows = await online.registry_query(
        "energystar_ups", {"brand": "Fixture", "model_number": "UPS-A"}
    )
    assert len(es_rows) == 1
    assert es_rows[0].brand == "Fixture"
    ul_link = online.channel_pages("ul_product_iq", "us")[0]
    refused_ul = await online.fetch(
        FetchTarget(link_id=ul_link.link_id), purpose="verify_candidate"
    )
    assert isinstance(refused_ul, FetchRefused)
    assert refused_ul.code == "TERMS_RESTRICTED"

    # Eval run keeps every live path off regardless of reviewed terms rows.
    eval_gw = FetchGateway(
        mode="ONLINE",
        policies=policies_by_host,
        source_policies=policies.by_source,
        snapshots=SnapshotRepo(),
        ledger=ReceiptLedger(),
        register_web=register_web,
        clock=lambda: CAPTURE,
        http=HttpFetch(
            transport.get_http_client,
            transport.call_context,
            HostPacer(1, lambda: 0.0, AsyncMock()),
            caller="product_discovery",
        ),
        evaluation=True,
        brave_api_key="synthetic-test-key",
    )
    with pytest.raises(PermissionError, match="EGRESS_DENIED"):
        await eval_gw.search("ups", class_hint="ups_static", max_results=1)
    maker_link = eval_gw.channel_pages("maker_site", "us")[0]
    refused_fetch = await eval_gw.fetch(
        FetchTarget(link_id=maker_link.link_id), purpose="verify_candidate"
    )
    assert isinstance(refused_fetch, FetchRefused)
    assert refused_fetch.code == "EGRESS_DENIED"
    with pytest.raises(PermissionError, match="EGRESS_DENIED"):
        await eval_gw.registry_query("energystar_ups", {"brand": "Fixture"})
