"""Integration tests for vendor_discovery live registry adapters (C12)."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, date, datetime
from hashlib import sha256
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from amber.core.contract import Mode
from amber.core.contract.registries import ErrorCode, OpenItemReason
from amber.core.contract.tasks.vendor_discovery import ResolveIdentifier
from amber.core.fetch import FetchGateway
from amber.core.fetch.fetch_http import HostPacer, HttpFetch
from amber.core.fetch.fetch_snapshot import SnapshotRepo
from amber.core.fetch.receipts import ReceiptLedger
from amber.core.fetch.terms import SourcePolicy
from amber.core.specialist import RunContext
from amber.core.verifier import Verifier
from amber.specialists.vendor_discovery.adapters.live import (
    LIVE_SOURCE_IDS,
    LiveQuotaTracker,
    lookup_live_registry,
)
from amber.specialists.vendor_discovery.config import DiscoveryConfig, load_config
from tests.fakes.fake_fetch_gateway import FakeFetchTransport, FakeResponse, register_web
from tests.integration.toy.toy import make_context

ROOT = Path(__file__).resolve().parents[3]
CONFIG_DIR = ROOT / "config"
CAPTURE = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)


def _live_payload(source_id: str) -> tuple[str, bytes, dict[str, object]]:
    if source_id == "gleif_api":
        body = {
            "data": [
                {
                    "id": "SYN1234567890LEI0001",
                    "attributes": {
                        "lei": "SYN1234567890LEI0001",
                        "entity": {
                            "legalName": {"name": "Synthetic Power Systems LLC"},
                            "status": "ACTIVE",
                            "legalAddress": {"postalCode": "20109", "country": "US"},
                        },
                    },
                }
            ]
        }
        return (
            "https://api.gleif.org/api/v1/lei-records",
            json.dumps(body).encode(),
            {"scheme": "LEI", "value": "SYN1234567890LEI0001"},
        )
    if source_id == "sam_entity":
        body = {
            "entityData": [
                {
                    "entityRegistration": {
                        "ueiSAM": "SYN123456789",
                        "legalBusinessName": "Synthetic Power Systems LLC",
                        "registrationStatus": "Active",
                    },
                    "coreData": {
                        "physicalAddress": {"zipCode": "20109", "stateOrProvinceCode": "VA"},
                        "naicsCodeList": [{"naicsCode": "335312"}],
                    },
                }
            ]
        }
        return (
            "https://api.sam.gov/entity-information/v3/entities",
            json.dumps(body).encode(),
            {"scheme": "UEI", "value": "SYN123456789"},
        )
    if source_id == "sec_tickers":
        body = {
            "cik": "0001234567",
            "name": "Synthetic Power Holdings Inc.",
            "tickers": ["SYNP"],
            "sic": "3621",
            "addresses": {"business": {"zipCode": "20109", "stateOrCountry": "VA"}},
        }
        return (
            "https://data.sec.gov/submissions/CIK0001234567.json",
            json.dumps(body).encode(),
            {"scheme": "SEC_CIK", "value": "0001234567"},
        )
    body = {
        "results": [
            {
                "recipient_id": "SYN-USA-001",
                "uei": "SYN123456789",
                "name": "Synthetic Power Systems LLC",
                "state_code": "VA",
                "postal_code": "20109",
            }
        ]
    }
    return (
        "https://api.usaspending.gov/api/v2/recipient/SYN123456789/",
        json.dumps(body).encode(),
        {"scheme": "UEI", "value": "SYN123456789"},
    )


def _online_setup(
    *,
    mode: Mode = "ONLINE",
    evaluation: bool = False,
    location_policy: str = "CLOUD_ALLOWED",
    web_mode: str = "ONLINE",
    caller: str = "amber",
    terms_allowed: bool = True,
    responses: dict[str, FakeResponse] | None = None,
) -> tuple[RunContext, FakeFetchTransport, DiscoveryConfig]:
    harness = make_context({})
    policies: dict[str, SourcePolicy] = {}
    checked = date(2026, 12, 3) if terms_allowed else None
    host_map = {
        "gleif_api": "api.gleif.org",
        "sam_entity": "api.sam.gov",
        "sec_tickers": "data.sec.gov",
        "usaspending_recipients": "api.usaspending.gov",
    }
    for sid, host in host_map.items():
        policies[host] = SourcePolicy(
            host=host,
            source_id=sid,
            terms_checked_at=checked,
            automation_allowed=terms_allowed,
            storage_allowed=True,
            benchmark_allowed=True,
        )
    time_now = [0.0]

    async def sleep(delay: float) -> None:
        time_now[0] += delay

    transport = FakeFetchTransport(responses or {})
    gateway = FetchGateway(
        mode=mode,
        policies=policies,
        snapshots=SnapshotRepo(),
        ledger=ReceiptLedger(),
        register_web=register_web,
        clock=lambda: CAPTURE,
        http=HttpFetch(
            transport.get_http_client,
            transport.call_context,
            HostPacer(1, lambda: time_now[0], sleep),
            caller="vendor_discovery",
        ),
        evaluation=evaluation,
    )
    cfg = load_config(CONFIG_DIR)
    if terms_allowed:
        updated = {
            sid: row.model_copy(update={"terms_checked_at": checked, "automation_allowed": True})
            if sid in host_map
            else row
            for sid, row in cfg.sources.items()
        }
        cfg = cfg.model_copy(update={"sources": updated})
    ctx = replace(
        harness.ctx,
        specialist_id="vendor_discovery",
        tool="vendor_discovery.find_vendors",
        fetch=gateway,
        llm=Mock(),
        profile=harness.ctx.profile.model_copy(
            update={
                "location_policy": location_policy,
                "web_mode": web_mode,
                "flags": {"eval_mode": caller == "eval_flag"},
            }
        ),
        request=harness.ctx.request.model_copy(
            update={
                "mode": mode,
                "caller": "eval.harness" if caller == "eval_caller" else caller,
            }
        ),
    )
    return ctx, transport, cfg


@pytest.mark.asyncio
@pytest.mark.parametrize("gate", ["offline", "private", "eval_flag", "eval_caller"])
async def test_vd_live_egress_denied_in_offline_private_and_eval(gate: str) -> None:
    url, payload, ident = _live_payload("gleif_api")
    ctx, transport, cfg = _online_setup(
        mode="OFFLINE_SNAPSHOT" if gate == "offline" else "ONLINE",
        location_policy="LOCAL_ONLY" if gate == "private" else "CLOUD_ALLOWED",
        web_mode="OFFLINE" if gate == "private" else "ONLINE",
        caller=gate if gate in {"eval_flag", "eval_caller"} else "amber",
        evaluation=gate in {"eval_flag", "eval_caller"},
        responses={url: FakeResponse(200, payload, {"content-type": "application/json"})},
    )
    outcome = await lookup_live_registry(
        ctx,
        cfg,
        source_id="gleif_api",
        identifier=ResolveIdentifier.model_validate(ident),
    )
    assert outcome.status == "egress_denied"
    assert outcome.error_code == ErrorCode.EGRESS_DENIED
    assert outcome.source == "none"
    assert not outcome.records
    assert not transport.requests


@pytest.mark.asyncio
async def test_vd_live_terms_restricted_source_emits_finding_and_open_item() -> None:
    cfg = load_config(CONFIG_DIR)
    for source_id in LIVE_SOURCE_IDS:
        assert source_id in cfg.sources
        row = cfg.sources[source_id]
        assert row.automation_allowed is False
        assert row.terms_checked_at is None
        assert not row.permits_automation

    url, payload, ident = _live_payload("gleif_api")
    ctx, transport, unreviewed_cfg = _online_setup(
        terms_allowed=False,
        responses={url: FakeResponse(200, payload, {"content-type": "application/json"})},
    )
    outcome = await lookup_live_registry(
        ctx,
        unreviewed_cfg,
        source_id="gleif_api",
        identifier=ResolveIdentifier.model_validate(ident),
    )
    assert outcome.status == "terms_restricted"
    assert outcome.error_code == ErrorCode.TERMS_RESTRICTED
    assert outcome.terms_finding is not None
    assert outcome.terms_finding["source_id"] == "gleif_api"
    assert outcome.terms_finding["automation_allowed"] is False
    assert outcome.open_item is not None
    assert outcome.open_item.reason_code == OpenItemReason.HUMAN_LOOKUP_REQUIRED
    assert outcome.open_item.blocking is False
    assert not transport.requests


@pytest.mark.asyncio
@pytest.mark.parametrize("source_id", LIVE_SOURCE_IDS)
async def test_vd_live_adapters_all_four_sources_via_ctx_fetch(source_id: str) -> None:
    url, payload, ident = _live_payload(source_id)
    digest = "sha256:" + sha256(payload).hexdigest()
    ctx, transport, cfg = _online_setup(
        responses={url: FakeResponse(200, payload, {"content-type": "application/json"})}
    )
    expected_fields = {
        "gleif_api": {
            "legal_name": "Synthetic Power Systems LLC",
            "scheme": "LEI",
            "number": "SYN1234567890LEI0001",
            "status": "ACTIVE_PER_REGISTRY",
            "postal_code": "20109",
        },
        "sam_entity": {
            "legal_name": "Synthetic Power Systems LLC",
            "scheme": "UEI",
            "number": "SYN123456789",
            "status": "ACTIVE_PER_REGISTRY",
            "postal_code": "20109",
        },
        "sec_tickers": {
            "legal_name": "Synthetic Power Holdings Inc.",
            "scheme": "SEC_CIK",
            "number": "0001234567",
            "status": "ACTIVE_PER_REGISTRY",
            "postal_code": "20109",
        },
        "usaspending_recipients": {
            "legal_name": "Synthetic Power Systems LLC",
            "scheme": "UEI",
            "number": "SYN123456789",
            "status": "ACTIVE_PER_REGISTRY",
            "postal_code": "20109",
        },
    }[source_id]
    ctx = replace(
        ctx,
        verifier=Verifier(None, manifest={digest: expected_fields}),
    )
    outcome = await lookup_live_registry(
        ctx,
        cfg,
        source_id=source_id,
        identifier=ResolveIdentifier.model_validate(ident),
    )
    assert outcome.status == "ok", outcome.detail
    assert outcome.source == "live"
    assert len(outcome.records) == 1
    hit = outcome.records[0]
    assert hit.source == "live"
    assert hit.source_id == source_id
    assert hit.row.content_hash == digest
    assert "legal_name" in hit.evidence
    assert all(ev.verified for ev in hit.evidence.values())
    assert transport.requests == [url]


@pytest.mark.asyncio
async def test_vd_live_quota_exhausted_falls_back_to_snapshot() -> None:
    url, payload, ident = _live_payload("sam_entity")
    digest = "sha256:" + sha256(payload).hexdigest()
    snapshot_row = {
        "snapshot_id": "SYN-SNAPSHOT",
        "record_ref": "SYN-SAM-SNAP-1",
        "content_hash": "sha256:snap-sam-1",
        "legal_name": "Synthetic Power Systems LLC",
        "scheme": "UEI",
        "number": "SYN123456789",
        "status": "ACTIVE_PER_REGISTRY",
    }
    ctx, transport, cfg = _online_setup(
        responses={url: FakeResponse(200, payload, {"content-type": "application/json"})}
    )
    registries = Mock(
        sources=Mock(return_value=["sam_entity"]),
        query=AsyncMock(return_value=[snapshot_row]),
    )
    ctx = replace(
        ctx,
        registries=registries,
        request=ctx.request.model_copy(update={"snapshot_id": "SYN-SNAPSHOT"}),
        verifier=Verifier(
            None,
            manifest={
                digest: {"content_hash": digest},
                "sha256:snap-sam-1": snapshot_row,
            },
        ),
    )
    quota = LiveQuotaTracker(limits={"sam_entity": 1})
    first = await lookup_live_registry(
        ctx,
        cfg,
        source_id="sam_entity",
        identifier=ResolveIdentifier.model_validate(ident),
        quota=quota,
    )
    assert first.status == "ok"
    assert first.source == "live"
    assert quota.remaining("sam_entity") == 0

    second = await lookup_live_registry(
        ctx,
        cfg,
        source_id="sam_entity",
        identifier=ResolveIdentifier.model_validate(ident),
        quota=quota,
    )
    assert second.status == "snapshot_fallback"
    assert second.source == "snapshot"
    assert second.quota_exhausted is True
    assert len(second.records) == 1
    assert second.records[0].source == "snapshot"
    assert second.records[0].row.record_ref == "SYN-SAM-SNAP-1"
    assert all(ev.verified for ev in second.records[0].evidence.values())
    assert len(transport.requests) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("exhausted", [False, True])
async def test_vd_live_rate_limit_retries_once(exhausted: bool) -> None:
    _url, payload, ident = _live_payload("gleif_api")
    digest = "sha256:" + sha256(payload).hexdigest()
    sequence = [
        FakeResponse(429, b"{}", {"Retry-After": "1"}),
        FakeResponse(429, b"{}", {"Retry-After": "1"})
        if exhausted
        else FakeResponse(200, payload, {"content-type": "application/json"}),
        FakeResponse(200, payload, {"content-type": "application/json"}),
    ]
    ctx, cfg = _online_setup()[0], _online_setup()[2]
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    class SequenceTransport(FakeFetchTransport):
        async def get(self, target_url: str, *, headers, follow_redirects, params=None):  # type: ignore[override]
            assert self.active
            self.requests.append(target_url)
            return sequence[len(self.requests) - 1]

    seq_transport = SequenceTransport({})
    gateway = FetchGateway(
        mode="ONLINE",
        policies={
            "api.gleif.org": SourcePolicy(
                host="api.gleif.org",
                source_id="gleif_api",
                terms_checked_at=date(2026, 12, 3),
                automation_allowed=True,
                storage_allowed=True,
                benchmark_allowed=True,
            )
        },
        snapshots=SnapshotRepo(),
        ledger=ReceiptLedger(),
        register_web=register_web,
        clock=lambda: CAPTURE,
        http=HttpFetch(
            seq_transport.get_http_client,
            seq_transport.call_context,
            HostPacer(1, lambda: 0.0, fake_sleep),
            caller="vendor_discovery",
        ),
    )
    manifest_row = {
        "legal_name": "Synthetic Power Systems LLC",
        "scheme": "LEI",
        "number": "SYN1234567890LEI0001",
        "status": "ACTIVE_PER_REGISTRY",
        "postal_code": "20109",
    }
    ctx = replace(
        ctx,
        fetch=gateway,
        verifier=Verifier(None, manifest={digest: manifest_row}),
    )
    outcome = await lookup_live_registry(
        ctx,
        cfg,
        source_id="gleif_api",
        identifier=ResolveIdentifier.model_validate(ident),
        sleep=fake_sleep,
    )
    assert len(seq_transport.requests) == 2
    if exhausted:
        assert outcome.status == "source_unavailable"
        assert outcome.error_code == ErrorCode.SOURCE_UNAVAILABLE
    else:
        assert outcome.status == "ok"
        assert outcome.source == "live"
        assert len(outcome.records) == 1
