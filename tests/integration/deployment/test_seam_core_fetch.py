"""Seam core/fetch -> amber.deployment (DOC3-private_deployment §P.11, L4): `HttpFetch` and
`FetchGateway` with the real `get_http_client` and `call_context` (run ids bound as the wiring
will bind them), the real guard and EgressLog writer, and a recording fake web host. A fetch
under `private` is EGRESS_DENIED with zero requests at the host; under `cloud` an allowlisted,
declared fetch commits one allow row."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from amber.core.fetch.fetch_http import HostPacer, HttpFetch
from amber.core.fetch.fetch_snapshot import load_snapshot_manifest
from amber.core.fetch.gateway import FetchGateway, FetchRefused, FetchTarget
from amber.core.fetch.terms import ChannelSource, SourcePolicy
from amber.deployment import EgressBlocked
from tests.fakes.fake_fetch_gateway import register_web
from tests.fakes.fake_fetch_receipt_repo import FakeFetchReceiptRepo
from tests.integration.deployment.dp_seam import Recorder, SeamRig, build, fetch_context

URL = "https://maker.example/sheet"
ROOT = Path(__file__).resolve().parents[3]
FETCH_ENTRY: dict[str, Any] = {
    "kind": "fetch",
    "purpose": "fetch.page",
    "destination_ref": "maker-web",
    "max_class": "public",
    "fields_sent": ["query"],
}
MAKER: dict[str, Any] = {
    "entry_id": "maker-web",
    "kind": "fetch",
    "host": "maker.example",
    "port": 443,
    "max_class": "public",
    "decision_ref": "syn-dec",
}


def _http(rig: SeamRig, recorder: Recorder) -> HttpFetch:
    time = [0.0]

    async def sleep(delay: float) -> None:
        time[0] += delay

    return HttpFetch(
        rig.factory(recorder.wrap()),
        fetch_context,
        HostPacer(1, lambda: time[0], sleep),
        caller="product_discovery",
    )


def _gateway(http: HttpFetch) -> FetchGateway:
    policy = SourcePolicy(
        host="maker.example",
        source_id="maker",
        terms_checked_at=date(2026, 11, 28),
        automation_allowed=True,
        storage_allowed=True,
    )
    policy.channel_pages = (ChannelSource(url=URL, label="Sheet", region_key="test"),)
    return FetchGateway(
        mode="ONLINE",
        policies={policy.host: policy},
        snapshots=load_snapshot_manifest(
            ROOT / "fixtures/product_discovery/c1-synthetic.yaml", ROOT
        ),
        ledger=FakeFetchReceiptRepo(),
        register_web=register_web,
        clock=lambda: datetime(2026, 11, 28, tzinfo=UTC),
        http=http,
    )


@pytest.mark.asyncio
async def test_private_fetch_is_egress_denied_and_sends_nothing(tmp_path: Path) -> None:
    rig = build(tmp_path, "private", manifests={"product_discovery": [FETCH_ENTRY]})
    recorder = Recorder()
    gateway = _gateway(_http(rig, recorder))
    link = gateway.channel_pages("maker", "test")[0]
    result = await gateway.fetch(FetchTarget(link_id=link.link_id), purpose="verify_candidate")
    assert isinstance(result, FetchRefused)
    assert result.code == "EGRESS_DENIED"
    assert recorder.requests == []
    [row] = rig.rows()
    assert (row["decision"], row["rule_id"], row["reason_code"], row["channel"]) == (
        "block",
        "PD-2",
        "NOT_ON_ALLOWLIST",
        "core.fetch",
    )
    assert row["destination"] == "maker.example:443"


@pytest.mark.asyncio
async def test_cloud_declared_fetch_commits_one_allow_row(tmp_path: Path) -> None:
    rig = build(
        tmp_path, "cloud", manifests={"product_discovery": [FETCH_ENTRY]}, allowlist=[MAKER]
    )
    recorder = Recorder()
    response = await _http(rig, recorder).get(URL, "fetch.page")
    assert response.status_code == 200
    assert [r.url.host for r in recorder.requests] == ["maker.example"]
    [row] = rig.rows()
    assert (row["decision"], row["destination_class"], row["data_class"]) == (
        "allow",
        "external",
        "public",
    )
    assert (row["request_id"], row["run_id"]) == ("req-1", "run-1")
    assert rig.writer.verify_chain(0, 1).ok


@pytest.mark.asyncio
async def test_cloud_each_redirect_hop_is_its_own_row(tmp_path: Path) -> None:
    """core/fetch follows redirects itself (`follow_redirects=False`), so each hop is a new
    guarded request: a hop to a host off the allowlist is refused before it is sent."""
    rig = build(
        tmp_path, "cloud", manifests={"product_discovery": [FETCH_ENTRY]}, allowlist=[MAKER]
    )
    recorder = Recorder(
        lambda _r: httpx.Response(302, headers={"location": "https://elsewhere.example/x"})
    )
    http = _http(rig, recorder)
    first = await http.get(URL, "fetch.page")
    assert first.status_code == 302
    with pytest.raises(EgressBlocked):
        await http.get(first.headers["location"], "fetch.page")
    assert [r.url.host for r in recorder.requests] == ["maker.example"]
    assert [(r["destination"], r["decision"]) for r in rig.rows()] == [
        ("maker.example:443", "allow"),
        ("elsewhere.example:443", "block"),
    ]


@pytest.mark.asyncio
async def test_undeclared_purpose_is_egress_denied(tmp_path: Path) -> None:
    """`FetchGateway` asks for robots.txt with purpose "robots" (and fetches with
    "verify_candidate"), which no manifest can declare (purposes are `<area>.<name>`): the
    fetch is refused, nothing is sent."""
    rig = build(
        tmp_path, "cloud", manifests={"product_discovery": [FETCH_ENTRY]}, allowlist=[MAKER]
    )
    recorder = Recorder()
    gateway = _gateway(_http(rig, recorder))
    link = gateway.channel_pages("maker", "test")[0]
    result = await gateway.fetch(FetchTarget(link_id=link.link_id), purpose="verify_candidate")
    assert isinstance(result, FetchRefused)
    assert result.code == "EGRESS_DENIED"
    assert recorder.requests == []
    assert [r["reason_code"] for r in rig.rows()] == ["NOT_IN_MANIFEST"]
