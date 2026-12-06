"""Private-mode integration tests for product_discovery (DOC4 C13, DOC3 §P.11)."""

from __future__ import annotations

import socket
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from amber.core.contract.registries import ErrorCode
from amber.core.llm import ReplayTransport, to_local_safe
from amber.core.llm.local_safe import lint as lint_local_safe
from amber.core.specialist import ProfileView
from amber.core.tools import shared_toolset
from amber.specialists.product_discovery.specialist import ProductDiscoverySpecialist
from tests.conftest import NetworkBlockedError
from tests.integration.product_discovery.test_pipeline import run_snapshot_case
from tests.integration.toy.replays import gateway_over
from tests.integration.toy.toy import make_context
from tests.unit.llm.fake_openai import FakeOpenAIServer, Reply

PRIVATE_FIXTURE = (
    Path(__file__).resolve().parents[3] / "fixtures/llm/product_discovery/value_sample_private.json"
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


def test_pd_private_toolset_registers_snapshot_only_and_local_safe_schemas() -> None:
    harness = make_context({})
    priv_ctx = replace(
        harness.ctx,
        specialist_id="product_discovery",
        tool="product_discovery.find_alternatives",
        profile=_private_profile(harness.ctx.profile),
    )
    toolset = ProductDiscoverySpecialist().toolset(priv_ctx)
    assert "search_snapshot" in toolset
    assert "search_web" not in toolset
    assert "registry_lookup" not in toolset
    shared_names = set(
        shared_toolset().specs()[i]["name"] for i in range(len(shared_toolset().specs()))
    )
    for spec in toolset.specs():
        assert lint_local_safe(to_local_safe(spec["parameters"])) == [], spec["name"]
        if spec["name"] not in shared_names:
            assert lint_local_safe(spec["parameters"]) == [], spec["name"]


@pytest.mark.asyncio
async def test_pd_private_blocks_online_and_maintains_zero_false_met(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _assert_network_blocked()
    spec = ProductDiscoverySpecialist()
    online_h = make_context(
        {
            "item_id": "ITEM-SYN",
            "equipment_class": "ats",
            "requirement_set_id": "RS-SYN",
            "reason": "LATE",
        }
    )
    gateway = Mock()
    online_ctx = replace(
        online_h.ctx,
        specialist_id="product_discovery",
        tool="product_discovery.find_alternatives",
        fetch=gateway,
        profile=_private_profile(online_h.ctx.profile),
        request=online_h.ctx.request.model_copy(update={"mode": "ONLINE", "document_ids": []}),
    )
    blocked = await spec.run(online_ctx.tool, online_ctx.request, online_ctx)
    assert blocked.status == "blocked"
    assert any(err.code == ErrorCode.POLICY_BLOCKED for err in blocked.errors)
    assert not gateway.mock_calls

    # Private two-step local replay parity + false-MET stays 0
    priv_server = FakeOpenAIServer().script(
        Reply(content="The offered operating voltage is 480 V."),
        Reply(content='{"value_string":"480 V"}'),
    )
    priv_env, _, _, _ = await run_snapshot_case(
        monkeypatch,
        "value_sample",
        llm=gateway_over(priv_server.transport(), "private"),
    )
    cloud_env, _, _, _ = await run_snapshot_case(
        monkeypatch,
        "value_sample",
        llm=gateway_over(
            ReplayTransport.load(
                Path(__file__).resolve().parents[3]
                / "fixtures/llm/product_discovery/value_sample.json"
            ),
            "cloud",
        ),
    )
    assert not priv_env.errors
    assert not cloud_env.errors
    priv_cell = next(f for f in priv_env.findings if f.type == "product_discovery.matrix_cell")
    cloud_cell = next(f for f in cloud_env.findings if f.type == "product_discovery.matrix_cell")
    assert priv_cell.payload["status"] == cloud_cell.payload["status"] == "MET_BY_EVIDENCE"

    # Mismatched unit in local replay keeps status UNKNOWN (false-MET stays 0)
    bad_server = FakeOpenAIServer().script(
        Reply(content="The unit value is 600 V."),
        Reply(content='{"value_string":"600 V"}'),
    )
    bad_env, _, _, _ = await run_snapshot_case(
        monkeypatch,
        "value_sample",
        llm=gateway_over(bad_server.transport(), "private"),
    )
    bad_cell = next(f for f in bad_env.findings if f.type == "product_discovery.matrix_cell")
    assert bad_cell.payload["status"] == "UNKNOWN"

    replay = ReplayTransport.load(PRIVATE_FIXTURE)
    assert replay.remaining == 2
    rep_env, _, _, _ = await run_snapshot_case(
        monkeypatch, "value_sample", llm=gateway_over(replay, "private")
    )
    assert replay.remaining == 0
    rep_cell = next(f for f in rep_env.findings if f.type == "product_discovery.matrix_cell")
    assert rep_cell.payload["status"] == "MET_BY_EVIDENCE"


@pytest.mark.asyncio
async def test_pd_private_model_unavailable_releases_nothing_no_cloud_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _assert_network_blocked()
    down = FakeOpenAIServer()
    down.down_hosts.add("llm:8080")
    env, _, _, _ = await run_snapshot_case(
        monkeypatch,
        "value_sample",
        llm=gateway_over(down.transport(), "private"),
    )
    assert env.status == "error"
    assert any(err.code == ErrorCode.MODEL_UNAVAILABLE for err in env.errors)
    assert not env.findings
    assert down.hosts == ["llm:8080"]
