"""Integration tests for prequal LiveRegistryClient and live exclusion checks (C12)."""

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
from amber.core.contract.tasks.prequal import CriterionTemplate, NotAssessedReason, TradeScope
from amber.core.fetch import FetchGateway
from amber.core.fetch.fetch_http import HostPacer, HttpFetch
from amber.core.fetch.fetch_snapshot import SnapshotRepo
from amber.core.fetch.receipts import ReceiptLedger
from amber.core.fetch.terms import SourcePolicy
from amber.core.store import ScopeGuard, open_store, sqlite_url
from amber.core.store.schema import metadata
from amber.core.verifier import Verifier
from amber.core.wiring import StoreHandle
from amber.specialists.prequal.adapters.live import LiveRegistryClient
from amber.specialists.prequal.domain.criteria_hash import criteria_set_hash
from amber.specialists.prequal.models import CriteriaSet
from amber.specialists.prequal.repo import PrequalRepo
from amber.specialists.prequal.specialist import PrequalSpecialist
from tests.fakes.fake_fetch_gateway import FakeFetchTransport, FakeResponse, register_web
from tests.integration.toy.toy import SCOPE_A, make_context
from tests.unit.prequal.test_criteria import criterion

UEI = "SYN123456789"
SAM_EXCLUSIONS_URL = "https://api.sam.gov/entity-information/v4/exclusions"
CAPTURE = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)


def _sam_exclusion_payload(uei: str = UEI) -> bytes:
    return json.dumps(
        {
            "excludedEntity": [
                {
                    "exclusionIdentification": {
                        "ueiSAM": uei,
                        "name": "Synthetic Supply Co",
                        "recordRef": "SYN-EXCL-LIVE-1",
                    },
                    "exclusionDetails": {
                        "classificationType": "Firm",
                        "activeDate": "2026-01-01",
                        "terminationDate": "2027-01-01",
                        "status": "active",
                    },
                }
            ]
        }
    ).encode()


class _SequenceTransport(FakeFetchTransport):
    def __init__(self, responses_seq: list[FakeResponse]) -> None:
        super().__init__({})
        self._seq = responses_seq

    async def get(self, url: str, *, headers, follow_redirects, params=None):  # type: ignore[override]
        assert self.active
        assert not follow_redirects
        assert headers["User-Agent"] == "AmberFetch"
        self.requests.append(url)
        idx = min(len(self.requests) - 1, len(self._seq) - 1)
        return self._seq[idx]


def _criteria_set() -> tuple[CriteriaSet, str]:
    rule = criterion(
        CriterionTemplate.exclusion_screen, operator="present", threshold=None, unit="enum"
    )
    criteria = CriteriaSet(
        criteria_set_id=rule.criteria_set_id,
        package_id="SYN-PACKAGE",
        version=1,
        policy_profile_id="prequal_default_us",
        policy_profile_hash="sha256:fixture",
        jurisdiction_profile_id="test",
        work_states=("VA",),
        package_value_usd=None,
        naics_code=None,
        trade_scope=TradeScope(work_states=["VA"]),
        criteria=(rule,),
        source_document_hashes={},
        restricted_templates={},
        frozen_at=None,
        hash=None,
        created_by_result_id="SYN-CRITERIA",
    )
    return criteria, criteria_set_hash(criteria)


@pytest.mark.asyncio
@pytest.mark.parametrize("gate", ["offline", "private", "eval_flag", "eval_caller"])
async def test_pq_live_egress_denied_never_falls_back(tmp_path: Path, gate: str) -> None:
    criteria, digest = _criteria_set()
    payload = _sam_exclusion_payload()
    transport = _SequenceTransport(
        [FakeResponse(200, payload, {"content-type": "application/json"})]
    )
    mode: Mode = "OFFLINE_SNAPSHOT" if gate == "offline" else "ONLINE"
    gateway = FetchGateway(
        mode=mode,
        policies={
            "api.sam.gov": SourcePolicy(
                host="api.sam.gov",
                source_id="sam_exclusions",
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
            transport.get_http_client,
            transport.call_context,
            HostPacer(1, lambda: 0.0, AsyncMock()),
            caller="vendor_prequalification",
        ),
        evaluation=gate in {"eval_flag", "eval_caller"},
    )
    harness = make_context(
        {
            "criteria_set_id": criteria.criteria_set_id,
            "criteria_set_hash": digest,
            "as_of_date": "2026-12-03",
            "registry_checks": {"enabled": ["sam_exclusions"], "mode": "live"},
            "vendors": [{"company_id": "SYN-COMPANY", "identifiers": {"uei": UEI}}],
        }
    )
    snap_registries = Mock(
        sources=Mock(return_value=["sam_exclusions"]),
        query=AsyncMock(return_value=[{"should": "never_be_called"}]),
    )
    store = await open_store(sqlite_url(tmp_path / "pq_egress.db"))
    try:
        guard = ScopeGuard.for_run({SCOPE_A}, harness.ctx.access)
        repo = PrequalRepo(store, guard, tables=metadata.tables)
        now = datetime(2026, 12, 3, tzinfo=UTC)
        await repo.save_criteria_set(criteria, scope_id=SCOPE_A, created_at=now)
        await repo.freeze_criteria_set(criteria.criteria_set_id, digest, scope_id=SCOPE_A, at=now)
        ctx = replace(
            harness.ctx,
            specialist_id="vendor_prequalification",
            tool="prequal.assess_vendors",
            llm=Mock(),
            fetch=gateway,
            registries=snap_registries,
            scope_ids=frozenset({SCOPE_A}),
            store=StoreHandle(store, guard, SCOPE_A),
            profile=harness.ctx.profile.model_copy(
                update={
                    "location_policy": "LOCAL_ONLY" if gate == "private" else "CLOUD_ALLOWED",
                    "web_mode": "OFFLINE" if gate == "private" else "ONLINE",
                    "flags": {"eval_mode": gate == "eval_flag"},
                }
            ),
            request=harness.ctx.request.model_copy(
                update={
                    "mode": mode,
                    "caller": "eval.harness" if gate == "eval_caller" else "amber",
                    "snapshot_id": "SYN-SNAPSHOT" if gate == "offline" else None,
                    "package_id": criteria.package_id,
                    "document_ids": [],
                }
            ),
        )
        client = LiveRegistryClient(ctx)
        direct = await client.lookup_uei(UEI, as_of=date(2026, 12, 3))
        assert direct.status == "egress_denied"
        assert direct.not_assessed_reason == NotAssessedReason.egress_denied
        assert direct.error_code == ErrorCode.EGRESS_DENIED
        assert not transport.requests

        outcome = await PrequalSpecialist().run(ctx.tool, ctx.request, ctx)
        assert outcome.status in {"abstained", "blocked", "partial"}
        assert any(err.code == ErrorCode.EGRESS_DENIED for err in outcome.errors)
        assert any(
            oi.reason_code == OpenItemReason.HUMAN_LOOKUP_REQUIRED for oi in outcome.open_items
        )
        assert not transport.requests
        snap_registries.query.assert_not_awaited()
    finally:
        await store.stop()
        store.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("retry_succeeds", [True, False])
async def test_pq_live_rate_limit_single_retry(tmp_path: Path, retry_succeeds: bool) -> None:
    criteria, digest = _criteria_set()
    payload = _sam_exclusion_payload()
    payload_hash = "sha256:" + sha256(payload).hexdigest()
    responses = [
        FakeResponse(429, b"{}", {"Retry-After": "1"}),
        FakeResponse(200, payload, {"content-type": "application/json"})
        if retry_succeeds
        else FakeResponse(429, b"{}", {"Retry-After": "1"}),
        FakeResponse(200, payload, {"content-type": "application/json"}),
    ]
    transport = _SequenceTransport(responses)
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    gateway = FetchGateway(
        mode="ONLINE",
        policies={
            "api.sam.gov": SourcePolicy(
                host="api.sam.gov",
                source_id="sam_exclusions",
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
            transport.get_http_client,
            transport.call_context,
            HostPacer(1, lambda: 0.0, AsyncMock()),
            caller="vendor_prequalification",
        ),
    )
    harness = make_context(
        {
            "criteria_set_id": criteria.criteria_set_id,
            "criteria_set_hash": digest,
            "as_of_date": "2026-12-03",
            "registry_checks": {"enabled": ["sam_exclusions"], "mode": "live"},
            "vendors": [{"company_id": "SYN-COMPANY", "identifiers": {"uei": UEI}}],
        }
    )
    payload_manifest = {
        "uei": UEI,
        "legal_name": "Synthetic Supply Co",
        "exclusion_status": "active",
        "effective_on": "2026-01-01",
        "valid_until": "2027-01-01",
        "snapshot_id": f"LIVE-{CAPTURE.date().isoformat()}",
        "record_ref": "SYN-EXCL-LIVE-1",
    }
    store = await open_store(sqlite_url(tmp_path / "pq_rate_limit.db"))
    try:
        guard = ScopeGuard.for_run({SCOPE_A}, harness.ctx.access)
        repo = PrequalRepo(store, guard, tables=metadata.tables)
        now = datetime(2026, 12, 3, tzinfo=UTC)
        await repo.save_criteria_set(criteria, scope_id=SCOPE_A, created_at=now)
        await repo.freeze_criteria_set(criteria.criteria_set_id, digest, scope_id=SCOPE_A, at=now)
        ctx = replace(
            harness.ctx,
            specialist_id="vendor_prequalification",
            tool="prequal.assess_vendors",
            llm=Mock(),
            fetch=gateway,
            verifier=Verifier(None, manifest={payload_hash: payload_manifest}),
            scope_ids=frozenset({SCOPE_A}),
            store=StoreHandle(store, guard, SCOPE_A),
            profile=harness.ctx.profile.model_copy(
                update={"location_policy": "CLOUD_ALLOWED", "web_mode": "ONLINE"}
            ),
            request=harness.ctx.request.model_copy(
                update={
                    "mode": "ONLINE",
                    "package_id": criteria.package_id,
                    "document_ids": [],
                }
            ),
        )
        client = LiveRegistryClient(ctx, sleep=fake_sleep)
        res = await client.lookup_uei(UEI, as_of=date(2026, 12, 3))
        assert len(transport.requests) == 2
        assert sleeps == [1]
        if retry_succeeds:
            assert res.status == "ok"
            assert len(res.hits) == 1
            assert res.hits[0].record.uei == UEI
            assert all(ev.verified for ev in res.hits[0].evidence)
        else:
            assert res.status == "source_unavailable"
            assert res.not_assessed_reason == NotAssessedReason.source_unavailable
            assert res.error_code == ErrorCode.SOURCE_UNAVAILABLE

        # Run full PrequalSpecialist against a fresh transport sequence
        transport.requests.clear()
        outcome = await PrequalSpecialist().run(ctx.tool, ctx.request, ctx)
        assert len(transport.requests) == 2
        if retry_succeeds:
            assert outcome.status == "needs_human", outcome.errors
            by_type = {f.type: f.payload for f in outcome.findings}
            assert by_type["registry_exclusion_hit"]["uei"] == UEI
            assert by_type["criterion_result"]["criterion_status"] == "not_met"
        else:
            assert any(err.code == ErrorCode.SOURCE_UNAVAILABLE for err in outcome.errors)
            assert any(
                oi.reason_code == OpenItemReason.HUMAN_LOOKUP_REQUIRED for oi in outcome.open_items
            )
    finally:
        await store.stop()
        store.close()


@pytest.mark.asyncio
async def test_pq_live_terms_restricted_refuses_before_transport() -> None:
    payload = _sam_exclusion_payload()
    transport = _SequenceTransport(
        [FakeResponse(200, payload, {"content-type": "application/json"})]
    )
    gateway = FetchGateway(
        mode="ONLINE",
        policies={
            "api.sam.gov": SourcePolicy(
                host="api.sam.gov",
                source_id="sam_exclusions",
                terms_checked_at=None,
                automation_allowed=False,
                storage_allowed=True,
                benchmark_allowed=True,
            )
        },
        snapshots=SnapshotRepo(),
        ledger=ReceiptLedger(),
        register_web=register_web,
        clock=lambda: CAPTURE,
        http=HttpFetch(
            transport.get_http_client,
            transport.call_context,
            HostPacer(1, lambda: 0.0, AsyncMock()),
            caller="vendor_prequalification",
        ),
    )
    harness = make_context({})
    ctx = replace(
        harness.ctx,
        specialist_id="vendor_prequalification",
        tool="prequal.assess_vendors",
        fetch=gateway,
        profile=harness.ctx.profile.model_copy(
            update={"location_policy": "CLOUD_ALLOWED", "web_mode": "ONLINE"}
        ),
        request=harness.ctx.request.model_copy(update={"mode": "ONLINE"}),
    )
    res = await LiveRegistryClient(ctx).lookup_uei(UEI, as_of=date(2026, 12, 3))
    assert res.status == "terms_restricted"
    assert res.not_assessed_reason == NotAssessedReason.terms_restricted
    assert res.error_code == ErrorCode.TERMS_RESTRICTED
    assert not transport.requests
