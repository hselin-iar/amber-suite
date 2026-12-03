from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from amber.core.contract import FetchReceipt
from amber.core.contract.tasks.vendor_discovery import SourceClass
from amber.core.fetch.receipts import ReceiptCheck
from amber.core.fetch.terms import SourcePolicy
from amber.core.store import CompanyRepo, ScopeGuard, open_store, sqlite_url
from amber.core.verifier import Verifier
from amber.core.wiring import StoreHandle
from amber.specialists.vendor_discovery.config import DiscoveryConfig, SourceRow, load_config
from amber.specialists.vendor_discovery.specialist import VendorDiscoverySpecialist
from tests.integration.toy.toy import SCOPE_A, make_context


@pytest.mark.asyncio
@pytest.mark.parametrize("use_point", [False, True])
@pytest.mark.parametrize(
    "channel",
    [
        SourceClass.REGISTRY_LICENCE,
        SourceClass.REGISTRY_FEDERAL,
        SourceClass.AWARD_NOTICE,
        SourceClass.OPEN_POI_DATASET,
    ],
)
async def test_ranked_registry_snapshot_filters_and_orders_vendors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    use_point: bool,
    channel: SourceClass,
) -> None:
    task: dict[str, object] = {
        "need": {"kind": "TRADE", "trade_code": "ELECTRICAL", "scope_summary": "Electrical trade"},
        "region": {"anchor": {"country": "US", "iso_3166_2": "US-VA"}},
        "roles": ["INSTALLER"],
        "source_classes": [channel.value],
    }
    if use_point:
        task["region"] = {
            "anchor": {"country": "US", "iso_3166_2": "US-VA"},
            "anchor_point": {"lat_deg": "37.00", "lon_deg": "-77.00"},
            "radius_km": 30,
        }
    harness = make_context(task)
    source_id = "synthetic_rank_fixture"
    monkeypatch.setenv("AMBER_RECEIPT_SEAL_KEY", "synthetic-seal-test-key")
    receipt = FetchReceipt(
        receipt_id="SYN-RANKED-RECEIPT",
        url="https://example.com/registry",
        final_url="https://example.com/registry",
        http_status=200,
        fetched_at=harness.clock.now(),
        content_hash="synthetic-content",
        warc_record_id="SYN-WARC",
        provider="snapshot",
        terms_decision="allowed",
        liveness_checked_at=None,
    )
    fetch = Mock(
        get_receipt=Mock(return_value=receipt),
        check_receipt=Mock(return_value=ReceiptCheck(valid=True)),
        source_policy=Mock(
            return_value=SourcePolicy(
                host="example.com",
                source_id=source_id,
                robots="allowed",
            )
        ),
    )
    original = load_config(Path("config"))
    source = SourceRow(
        source_class=channel,
        family="synthetic",
        rank=1,
        valid_days=30,
        confers=["identity", "location", "role", "fit"],
        automation_allowed=False,
        storage_allowed="snapshot",
        benchmark_allowed=True,
        attribution="Synthetic test records",
        offline_snapshot=True,
    )
    config = original.model_copy(update={"sources": {source_id: source}})

    def config_for_test(_root: Path) -> DiscoveryConfig:
        return config

    monkeypatch.setattr(
        "amber.specialists.vendor_discovery.specialist.load_config", config_for_test
    )

    def row(
        index: int,
        date: str,
        *,
        status: str = "ACTIVE_PER_REGISTRY",
        region: str = "US-VA",
    ) -> dict[str, str]:
        return {
            "snapshot_id": "SYN-SNAPSHOT",
            "record_ref": f"SYN-ROW-{index}",
            "content_hash": f"sha256:synthetic-{index}",
            "scheme": "LICENCE",
            "jurisdiction": "us_va",
            "number": f"SYN-{index}",
            "legal_name": f"Synthetic Electrical {index}",
            "status": status,
            "role": "INSTALLER",
            "licence_class": "ELE",
            "region_code": region,
            "observed_on": date,
            "fetch_receipt_id": receipt.receipt_id,
        }

    today = harness.clock.today()
    older = row(1, (today - timedelta(days=4)).isoformat())
    newer = row(2, (today - timedelta(days=1)).isoformat())
    inactive = row(3, today.isoformat(), status="INACTIVE_PER_REGISTRY")
    outside = row(4, today.isoformat(), region="US-CA")
    current = row(5, today.isoformat())
    contradictory = row(6, today.isoformat(), status="INACTIVE_PER_REGISTRY")
    contradictory["number"] = current["number"]
    contradictory["legal_name"] = current["legal_name"]
    unsupported = row(7, today.isoformat())
    stale = row(8, (today - timedelta(days=31)).isoformat())
    future = row(9, (today + timedelta(days=1)).isoformat())
    rows = [older, inactive, outside, newer, current, contradictory, stale, future, unsupported]
    outside_radius = row(10, today.isoformat())
    if use_point:
        for item in [*rows, outside_radius]:
            item.update(
                {
                    "lat_deg": "37.10" if item in (older, newer) else "37.12",
                    "lon_deg": "-77.00",
                    "precision_km": "0.1",
                    "registered_address": "Synthetic Test Address",
                }
            )
        outside_radius["lat_deg"] = "38.00"
        rows.insert(-1, outside_radius)
        far_duplicate = {
            **outside_radius,
            "content_hash": "sha256:synthetic-11",
            "record_ref": "SYN-ROW-11",
            "number": older["number"],
            "legal_name": older["legal_name"],
        }
        rows.insert(-1, far_duplicate)
    if channel != SourceClass.REGISTRY_LICENCE:
        for item in rows:
            del item["licence_class"]
            del item["role"]
            del item["number"]
            del item["scheme"]
            del item["jurisdiction"]
            item["naics"] = "238210"
        rows = [older, outside, inactive, stale, future, unsupported]
        if use_point:
            rows.insert(-1, outside_radius)
            for key in ("licence_class", "role", "number", "scheme", "jurisdiction"):
                outside_radius.pop(key, None)
            outside_radius["naics"] = "238210"
    registries = Mock(
        sources=Mock(return_value=[source_id]),
        query=AsyncMock(return_value=rows),
    )
    ledger = Verifier(None, manifest={item["content_hash"]: item for item in rows[:-1]})
    llm = Mock()
    store = await open_store(sqlite_url(tmp_path / "ranking.db"))
    try:
        guard = ScopeGuard.for_run({SCOPE_A}, harness.ctx.access)
        ctx = replace(
            harness.ctx,
            specialist_id="vendor_discovery",
            tool="vendor_discovery.find_vendors",
            scope_ids=frozenset({SCOPE_A}),
            store=StoreHandle(store, guard, SCOPE_A),
            verifier=ledger,
            registries=registries,
            fetch=fetch,
            llm=llm,
            request=harness.ctx.request.model_copy(
                update={"snapshot_id": "SYN-SNAPSHOT", "document_ids": []}
            ),
        )
        envelope = await VendorDiscoverySpecialist().run(ctx.tool, ctx.request, ctx)
        if channel != SourceClass.REGISTRY_LICENCE:
            assert envelope.status == "partial", envelope.errors
            (finding,) = envelope.findings
            assert finding.type == "vendor_discovery.vendor_lead_unranked"
            assert finding.payload["surface_name"] == older["legal_name"]
            assert finding.payload["identity_status"] == "UNVERIFIED"
            assert finding.payload["fetch_receipt_ids"] == [receipt.receipt_id]
            assert all(item.verified for item in envelope.evidence)
            llm.chat.assert_not_called()
            return
        candidates = [
            finding.payload
            for finding in envelope.findings
            if finding.type == "vendor_discovery.vendor_candidate"
        ]
        assert envelope.status == "partial", envelope.errors
        assert [c["legal_name"] for c in candidates] == [newer["legal_name"], older["legal_name"]]
        assert [c["rank"] for c in candidates] == [1, 2]
        if use_point:
            assert all(c["anchor_precision"] == "POINT" for c in candidates)
            assert all(c["distance_km"] == "11.1" for c in candidates)
            assert all(c["distance_basis"] == "REGISTERED_ADDRESS" for c in candidates)
        else:
            assert all(
                c["anchor_precision"] == "REGION" and c["distance_km"] is None for c in candidates
            )
        assert envelope.evidence
        assert all(item.verified for item in envelope.evidence)
        assert all(c["fetch_receipt_ids"] == [receipt.receipt_id] for c in candidates)
        companies = CompanyRepo(store)
        for rejected in (inactive, outside, current, unsupported, stale, future, outside_radius):
            assert companies.by_identifier("LICENCE", "us_va", rejected["number"]) is None
        fetch.check_receipt.return_value = ReceiptCheck(valid=False)
        rejected = await VendorDiscoverySpecialist().run(ctx.tool, ctx.request, ctx)
        assert rejected.status == "abstained"
        assert not rejected.findings
        assert not rejected.evidence
        llm.chat.assert_not_called()
    finally:
        await store.stop()
        store.close()
