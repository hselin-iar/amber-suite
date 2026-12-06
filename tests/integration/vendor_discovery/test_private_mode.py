"""Private-mode integration tests for vendor_discovery (DOC4 C13, DOC3 §P.11)."""

from __future__ import annotations

import json
import socket
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from amber.core.contract.registries import ErrorCode
from amber.core.contract.tasks.vendor_discovery import IdentityStatus
from amber.core.llm import ReplayTransport, to_local_safe
from amber.core.llm.local_safe import lint as lint_local_safe
from amber.core.specialist import ProfileView
from amber.core.store import CompanyRepo, ScopeGuard, open_store, sqlite_url
from amber.core.tools import shared_toolset
from amber.core.verifier import Verifier
from amber.core.wiring import StoreHandle
from amber.specialists.vendor_discovery.mint import CompanyMinter, MintBlocked
from amber.specialists.vendor_discovery.specialist import VendorDiscoverySpecialist
from tests.conftest import NetworkBlockedError
from tests.integration.toy.replays import gateway_over
from tests.integration.toy.toy import DOC_A, SCOPE_A, make_context
from tests.integration.vendor_discovery.test_listing_replay import run_listing
from tests.unit.llm.fake_openai import FakeOpenAIServer, Reply

PRIVATE_FIXTURE = (
    Path(__file__).resolve().parents[3] / "fixtures/llm/vendor_discovery/listing_private.json"
)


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


def test_vd_private_toolset_omits_search_web_and_live_registry_lookup() -> None:
    harness = make_context({})
    priv_ctx = replace(
        harness.ctx,
        specialist_id="vendor_discovery",
        tool="vendor_discovery.find_vendors",
        profile=_private_profile(harness.ctx.profile),
    )
    toolset = VendorDiscoverySpecialist().toolset(priv_ctx)
    assert "search_snapshot" in toolset
    assert "propose_candidate" in toolset
    assert "search_web" not in toolset
    assert "registry_lookup" not in toolset
    shared_names = {entry["name"] for entry in shared_toolset().specs()}
    for spec in toolset.specs():
        assert lint_local_safe(to_local_safe(spec["parameters"])) == [], spec["name"]
        if spec["name"] not in shared_names:
            assert lint_local_safe(spec["parameters"]) == [], spec["name"]


@pytest.mark.asyncio
async def test_vd_private_blocks_online_and_recheck_runs_when_model_unavailable(
    tmp_path: Path,
) -> None:
    _assert_network_blocked()
    spec = VendorDiscoverySpecialist()
    online_h = make_context(
        {
            "need": {"kind": "PRODUCT_CLASS", "equipment_class": "ats", "scope_summary": "ATS"},
            "region": {"anchor": {"country": "US", "iso_3166_2": "US-VA"}},
        }
    )
    online_ctx = replace(
        online_h.ctx,
        specialist_id="vendor_discovery",
        tool="vendor_discovery.find_vendors",
        profile=_private_profile(online_h.ctx.profile),
        request=online_h.ctx.request.model_copy(update={"mode": "ONLINE"}),
    )
    blocked = await spec.run(online_ctx.tool, online_ctx.request, online_ctx)
    assert blocked.status == "blocked"
    assert any(err.code == ErrorCode.POLICY_BLOCKED for err in blocked.errors)

    # Code-only recheck_entities still runs even with dead local model
    store = await open_store(sqlite_url(tmp_path / "vd_recheck.db"))
    try:
        guard = ScopeGuard.for_run({SCOPE_A}, online_h.ctx.access)
        sh = StoreHandle(store, guard, SCOPE_A)
        minter = sh.repo(CompanyMinter)
        minted = await minter.mint_or_reuse(
            IdentityStatus.REGISTRY_MATCHED,
            [("UEI", "", "SYN123456789")],
            unresolved_match=False,
            legal_name="Synthetic Supply",
            source_id="synthetic_vendor_discovery",
            observed_at=online_h.clock.now(),
            evidence_id="EV-SYN-1",
        )
        assert not isinstance(minted, MintBlocked)
        cid = minted.company_id
        assert CompanyRepo(store).get(cid) is not None
        row = {
            "snapshot_id": "SYN-SNAPSHOT",
            "record_ref": "SYN-ROW",
            "content_hash": "sha256:syn-row",
            "legal_name": "Synthetic Supply",
            "scheme": "UEI",
            "number": "SYN123456789",
            "status": "INACTIVE_PER_REGISTRY",
        }
        down = FakeOpenAIServer()
        down.down_hosts.add("llm:8080")
        recheck_h = make_context({"company_ids": [cid], "checks": ["STATUS"]})
        recheck_ctx = replace(
            recheck_h.ctx,
            specialist_id="vendor_discovery",
            tool="vendor_discovery.recheck_entities",
            profile=_private_profile(recheck_h.ctx.profile),
            store=StoreHandle(store, guard, SCOPE_A),
            scope_ids=frozenset({SCOPE_A}),
            llm=gateway_over(down.transport(), "private"),
            registries=Mock(
                sources=Mock(return_value=["synthetic_vendor_discovery"]),
                query=AsyncMock(return_value=[row]),
            ),
            verifier=Verifier(None, manifest={"sha256:syn-row": row}),
            request=recheck_h.ctx.request.model_copy(
                update={"snapshot_id": "SYN-SNAPSHOT", "document_ids": [DOC_A]}
            ),
        )
        env = await spec.run(recheck_ctx.tool, recheck_ctx.request, recheck_ctx)
        assert env.status != "error", env.errors
        assert any(f.type == "vendor_discovery.inactive_entity" for f in env.findings)
        assert not down.hosts
    finally:
        await store.stop()
        store.close()


@pytest.mark.asyncio
async def test_vd_private_two_step_listing_and_model_unavailable() -> None:
    _assert_network_blocked()
    server = FakeOpenAIServer().script(
        Reply(content="Listed company name: Synthetic Supply."),
        Reply(content=json.dumps({"surface_names": ["Synthetic Supply"]})),
    )
    priv_env = await run_listing(gateway_over(server.transport(), "private"))
    assert not priv_env.errors
    (finding,) = priv_env.findings
    assert finding.payload["surface_name"] == "Synthetic Supply"

    replay = ReplayTransport.load(PRIVATE_FIXTURE)
    assert replay.remaining == 2
    rep_env = await run_listing(gateway_over(replay, "private"))
    assert replay.remaining == 0
    assert rep_env.findings[0].payload["surface_name"] == "Synthetic Supply"

    down = FakeOpenAIServer()
    down.down_hosts.add("llm:8080")
    down_env = await run_listing(gateway_over(down.transport(), "private"))
    assert down_env.status == "error"
    assert any(err.code == ErrorCode.MODEL_UNAVAILABLE for err in down_env.errors)
    assert not down_env.findings
    assert down.hosts == ["llm:8080"]
