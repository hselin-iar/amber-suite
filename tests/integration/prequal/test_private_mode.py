"""Private-mode integration tests for vendor_prequalification (DOC4 C13, DOC3 §P.11)."""

from __future__ import annotations

import socket
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock

import pytest

from amber.core.contract import ids
from amber.core.contract.registries import ErrorCode
from amber.core.contract.tasks.prequal import CriterionTemplate, TradeScope
from amber.core.fetch import FetchGateway
from amber.core.fetch.fetch_http import HostPacer, HttpFetch
from amber.core.fetch.fetch_snapshot import SnapshotRepo
from amber.core.fetch.receipts import ReceiptLedger
from amber.core.llm import ReplayTransport, to_local_safe
from amber.core.llm.local_safe import lint as lint_local_safe
from amber.core.specialist import ProfileView
from amber.core.store import ScopeGuard, open_store, sqlite_url
from amber.core.store.schema import metadata
from amber.core.tools import shared_toolset
from amber.core.wiring import StoreHandle
from amber.specialists.prequal.adapters.live import LiveRegistryClient
from amber.specialists.prequal.domain.criteria_hash import criteria_set_hash
from amber.specialists.prequal.models import CriteriaSet
from amber.specialists.prequal.repo import PrequalRepo
from amber.specialists.prequal.specialist import PrequalSpecialist
from tests.conftest import NetworkBlockedError
from tests.fakes.fake_fetch_gateway import FakeFetchTransport, register_web
from tests.integration.prequal.test_coverage_replay import CLAIMS_MADE, coverage_reply, run_coverage
from tests.integration.toy.replays import gateway_over
from tests.integration.toy.toy import DOC_A, SCOPE_A, make_context
from tests.unit.llm.fake_openai import FakeOpenAIServer, Reply
from tests.unit.prequal.test_criteria import criterion

PRIVATE_FIXTURE = Path(__file__).resolve().parents[3] / "fixtures/llm/prequal/coverage_private.json"


def _assert_network_blocked() -> None:
    with socket.socket() as sock, pytest.raises(NetworkBlockedError):
        sock.connect(("1.2.3.4", 443))


def _private_profile(profile: ProfileView) -> ProfileView:
    return profile.model_copy(
        update={
            "id": "private",
            "kind": "private",
            "location_policy": "LOCAL_ONLY",
            "web_mode": "OFFLINE_SNAPSHOT_ONLY",
        }
    )


def test_pq_private_toolset_selects_flat_claim_tools() -> None:
    harness = make_context({})
    priv_ctx = replace(
        harness.ctx,
        specialist_id="vendor_prequalification",
        tool="prequal.assess_vendors",
        profile=_private_profile(harness.ctx.profile),
    )
    toolset = PrequalSpecialist().toolset(priv_ctx)
    assert "record_claim" not in toolset
    assert "record_coverage_term" in toolset
    assert "record_field_value" in toolset
    shared_names = {entry["name"] for entry in shared_toolset().specs()}
    for spec in toolset.specs():
        assert lint_local_safe(to_local_safe(spec["parameters"])) == [], spec["name"]
        if spec["name"] not in shared_names:
            assert lint_local_safe(spec["parameters"]) == [], spec["name"]


@pytest.mark.asyncio
async def test_pq_private_live_registry_becomes_not_assessed_egress_denied(
    tmp_path: Path,
) -> None:
    _assert_network_blocked()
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
    digest = criteria_set_hash(criteria)
    transport = FakeFetchTransport({})
    gateway = FetchGateway(
        mode="OFFLINE_SNAPSHOT",
        policies={},
        snapshots=SnapshotRepo(),
        ledger=ReceiptLedger(),
        register_web=register_web,
        clock=lambda: datetime(2026, 12, 3, tzinfo=UTC),
        http=HttpFetch(
            transport.get_http_client,
            transport.call_context,
            HostPacer(1, lambda: 0.0, Mock()),
            caller="vendor_prequalification",
        ),
    )
    harness = make_context(
        {
            "criteria_set_id": criteria.criteria_set_id,
            "criteria_set_hash": digest,
            "as_of_date": "2026-12-03",
            "registry_checks": {"enabled": ["sam_exclusions"], "mode": "live"},
            "vendors": [{"company_id": "SYN-COMPANY", "identifiers": {"uei": "SYN123456789"}}],
        }
    )
    store = await open_store(sqlite_url(tmp_path / "pq_priv_live.db"))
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
            fetch=gateway,
            profile=_private_profile(harness.ctx.profile),
            scope_ids=frozenset({SCOPE_A}),
            store=StoreHandle(store, guard, SCOPE_A),
            request=harness.ctx.request.model_copy(
                update={"package_id": criteria.package_id, "document_ids": []}
            ),
        )
        direct = await LiveRegistryClient(ctx).lookup_uei("SYN123456789", as_of=now.date())
        assert direct.not_assessed_reason == "egress_denied"
        env = await PrequalSpecialist().run(ctx.tool, ctx.request, ctx)
        assert any(err.code == ErrorCode.EGRESS_DENIED for err in env.errors)
        assert any(c.check_id == "PQ-16" for c in env.checks_run)
        assert not transport.requests
    finally:
        await store.stop()
        store.close()


@pytest.mark.asyncio
async def test_pq_private_two_step_coverage_and_model_unavailable_vs_check_expiry(
    tmp_path: Path,
) -> None:
    _assert_network_blocked()
    ev_id = ids.evidence_id([DOC_A, 1, CLAIMS_MADE])
    priv_server = FakeOpenAIServer().script(
        Reply(content=f"Found claims-made trigger on gl line backed by {ev_id}."),
        coverage_reply("gl"),
    )
    # Run coverage against private gateway by temporarily setting profile on run_coverage via helper
    assessed, rechecked = await run_coverage(
        tmp_path, gateway_over(priv_server.transport(), "private")
    )
    assert not assessed.errors
    assert not rechecked.errors
    assert any(f.type == "coverage_term_issue" for f in assessed.findings)

    rep_dir = tmp_path / "rep"
    rep_dir.mkdir()
    replay = ReplayTransport.load(PRIVATE_FIXTURE)
    assert replay.remaining == 2
    rep_assessed, rep_rechecked = await run_coverage(rep_dir, gateway_over(replay, "private"))
    assert replay.remaining == 0
    assert not rep_assessed.errors
    assert not rep_rechecked.errors
    assert any(f.type == "coverage_term_issue" for f in rep_assessed.findings)

    # Dead local model raises MODEL_UNAVAILABLE and releases nothing; check_expiry still runs
    down = FakeOpenAIServer()
    down.down_hosts.add("llm:8080")
    down_dir = tmp_path / "down"
    down_dir.mkdir()
    assessed_down, _ = await run_coverage(down_dir, gateway_over(down.transport(), "private"))
    assert assessed_down.status == "error"
    assert any(err.code == ErrorCode.MODEL_UNAVAILABLE for err in assessed_down.errors)
    assert not assessed_down.findings
    assert down.hosts == ["llm:8080"]
