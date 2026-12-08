from collections.abc import AsyncIterator
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from typing import Any, Literal
from unittest.mock import Mock
from urllib.parse import urlsplit

import pytest
import pytest_asyncio
from fastapi.testclient import TestClient
from warcio.statusandheaders import StatusAndHeaders  # pyright: ignore[reportMissingTypeStubs]
from warcio.warcwriter import WARCWriter  # pyright: ignore[reportMissingTypeStubs]

from amber.core.contract import Envelope, Request
from amber.core.evidence import DocumentReader
from amber.core.fetch.gateway import FetchGateway, FetchRefused, FetchTarget
from amber.core.fetch.receipts import content_hash
from amber.core.fetch.terms import SourcePolicy
from amber.core.ingest import InMemoryDocumentRepo, OriginalStore, load_ingest_config
from amber.core.llm import ReplayTransport
from amber.core.specialist import RulePackView, RunContext
from amber.core.store import SnapshotRecord, SnapshotRepo, Store, open_store, sqlite_url
from amber.core.verifier import Verifier
from amber.servers.auth import ApiKeys, Principal
from amber.servers.http_app import create_app
from amber.specialists.lead_time.adapters.sources_registry import load_sources_registry
from amber.specialists.lead_time.specialist import LeadTimeSpecialist
from tests.fakes.fake_fetch_receipt_repo import FakeFetchReceiptRepo
from tests.integration.coordinator.harness import ToyWiring, coordinator
from tests.integration.lead_time.test_pipeline_model_replay import WORKED_EXAMPLE_FIXTURE
from tests.integration.toy.replays import gateway_over
from tests.integration.toy.toy import DOC_A, DOC_B, SCOPE_A, SCOPE_B, make_context


@pytest_asyncio.fixture
async def snapshot_store(tmp_path: Path) -> AsyncIterator[Store]:
    store = await open_store(sqlite_url(tmp_path / "snapshot.db"))
    try:
        yield store
    finally:
        await store.stop()
        store.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("with_quote", "scoped", "quantiles"),
    [
        (True, False, (420, 456, 519)),
        (False, False, (420, 504, 567)),
        (True, True, (420, 456, 519)),
    ],
)
async def test_estimate_pools_verified_reference_ranges(
    with_quote: bool,
    scoped: bool,
    quantiles: tuple[int, int, int],
    tmp_path: Path,
    snapshot_store: Store,
) -> None:
    task = {
        "items": [
            {
                "item_id": "SYN-LT",
                "equipment_class": "other",
                "equipment_subclass": "distribution_transformer",
                "quantity": 1,
                "quote_refs": [{"document_id": DOC_A}] if with_quote else [],
                "testing": "witness_fat",
            }
        ],
        "ship_to_region": {"country": "US", "postal_code": "20101"},
        "accept_default_milestones": True,
    }
    today = make_context(task).clock.now().date()
    replay = ReplayTransport.load(WORKED_EXAMPLE_FIXTURE) if with_quote else ReplayTransport([])
    assert replay.remaining == int(with_quote)
    harness = make_context(
        task,
        texts={
            DOC_A: (
                SCOPE_A,
                "Estimated delivery: 449 days from order to site.\n"
                f"Valid until: {today.isoformat()}\nQuantity: 1\nTerms: DAP",
            ),
            DOC_B: (
                SCOPE_B,
                "Distribution transformer lead time: 392 to 602 days "
                f"in {today.year} from order to site.",
            ),
        },
        llm=gateway_over(replay, "cloud"),
    )
    source = load_sources_registry(Path("config/sources.yaml"))[0]
    assert source.url
    text = harness.ctx.docs.page(DOC_B, 1).text
    body = (
        f"<html><body><article><p>{text}</p></article></body></html>".encode()
        if scoped
        else text.encode()
    )
    media = "text/html" if scoped else "text/plain"
    archive = tmp_path / "synthetic-reference.warc"
    capture_id = "<urn:uuid:00000000-0000-0000-0000-000000000007>"
    with archive.open("wb") as stream:
        writer = WARCWriter(stream, gzip=False)
        headers = StatusAndHeaders("200 OK", [("Content-Type", media)], protocol="HTTP/1.1")
        record = writer.create_warc_record(  # pyright: ignore[reportUnknownMemberType]
            source.url,
            "response",
            payload=BytesIO(body),
            http_headers=headers,
            warc_headers_dict={"WARC-Record-ID": capture_id},
        )
        writer.write_record(record)  # pyright: ignore[reportUnknownMemberType]

    async def register_web(url: str, capture: bytes, media_type: str) -> tuple[str, int]:
        assert url == source.url
        assert capture == body
        assert media_type == "text/plain"
        return DOC_B, 1

    host = urlsplit(source.url).hostname
    assert host
    snapshots = SnapshotRepo(snapshot_store)
    snapshot_id = "SYN-ESTIMATE"
    request = harness.ctx.request.model_copy(
        update={
            "snapshot_id": snapshot_id,
            "document_ids": [DOC_A] if scoped else harness.ctx.request.document_ids,
        }
    )
    repository = InMemoryDocumentRepo()
    originals = OriginalStore(tmp_path / "originals")
    docs = DocumentReader(
        repository, originals, load_ingest_config(), scope_ids={SCOPE_A}, temp_dir=tmp_path
    )
    policies = {
        host: SourcePolicy(
            host=host,
            source_id=source.source_id,
            terms_checked_at=source.terms_checked_at,
            automation_allowed=source.automation_allowed,
            storage_allowed=True,
        )
    }
    await snapshots.add(
        SnapshotRecord(
            snapshot_id,
            harness.clock.now(),
            {
                "pages": [
                    {
                        "page_id": "SYN-PAGE",
                        "source_id": source.source_id,
                        "url": source.url,
                        "title": "Synthetic",
                        "text": text,
                        "path": archive.name,
                        "archive_hash": content_hash(archive.read_bytes()),
                        "warc_record_id": capture_id,
                        "fetched_at": harness.clock.now().isoformat(),
                        "content_hash": content_hash(body),
                        "robots": "allowed",
                    }
                ],
            },
        )
    )
    stored = snapshots.get(snapshot_id)
    assert stored is not None

    def scoped_fetch(incoming: Request, scope: str) -> FetchGateway | None:
        return FetchGateway.from_scoped_snapshot(
            incoming,
            snapshots=snapshots,
            root=tmp_path,
            policies=policies,
            ledger=FakeFetchReceiptRepo(),
            documents=repository,
            originals=originals,
            scope_id=scope,
            clock=harness.clock.now,
        )

    fetch = None
    if scoped:
        other_request = request.model_copy(update={"snapshot_id": "SYN-MISSING"})
        assert scoped_fetch(other_request, SCOPE_A) is None
    else:
        fetch = FetchGateway.from_stored_snapshot(
            stored,
            root=tmp_path,
            policies=policies,
            ledger=FakeFetchReceiptRepo(),
            register_web=register_web,
            clock=harness.clock.now,
        )
    rulepack = RulePackView.load(Path("config/rulepacks/lead_time.yaml"))
    rulepack = replace(rulepack, values={**rulepack.values, "rank_weights": {"R1": 1.0}})
    reader = harness.ctx.docs
    if scoped:

        def routed(name: str) -> Mock:
            def route(doc_id: str, *args: Any, **kwargs: Any) -> Any:
                target = harness.ctx.docs if doc_id == DOC_A else docs
                return getattr(target, name)(doc_id, *args, **kwargs)

            return Mock(side_effect=route)

        reader = Mock(**{name: routed(name) for name in ("document", "page", "page_count", "cite")})
    ctx = replace(
        harness.ctx,
        docs=reader,
        scope_ids=frozenset({SCOPE_A}) if scoped else harness.ctx.scope_ids,
        specialist_id="lead_time_prediction",
        tool="lead_time.estimate_lead_time",
        fetch=fetch,
        rulepack=rulepack,
        request=request,
    )
    if scoped:
        wiring = ToyWiring(clock=harness.clock)

        def with_scoped_capture(*, request: Request, **handles: Any) -> RunContext:
            actual = wiring.context(request=request, **handles)
            assert actual.request.snapshot_id == snapshot_id
            assert actual.request.document_ids == [DOC_A]
            return replace(
                actual,
                docs=reader,
                llm=ctx.llm,
                rulepack=rulepack,
                scope_ids=frozenset({SCOPE_A}),
                fetch=scoped_fetch(actual.request, SCOPE_A),
            )

        actual_wiring = Mock(wraps=wiring, context=Mock(side_effect=with_scoped_capture))
        coord, _ = coordinator(LeadTimeSpecialist, wiring=actual_wiring)
        keys = ApiKeys.from_plain({"synthetic-key": Principal(caller="amber", roles=("caller",))})
        with TestClient(create_app(coord, keys)) as client:
            response = client.post(
                "/v1/lead_time_prediction/estimate_lead_time",
                json=request.model_dump(mode="json", exclude={"access"}),
                headers={"Authorization": "Bearer synthetic-key"},
            )
        assert response.status_code == 200, response.text
        actual_wiring.context.assert_called_once()
        result = Envelope.model_validate(response.json())
    else:
        result = await LeadTimeSpecialist().run(ctx.tool, ctx.request, ctx)
    assert not result.errors
    assert replay.remaining == 0
    assert result.findings, result.open_items
    (finding,) = result.findings
    assert tuple(finding.payload[key] for key in ("p10_days", "p50_days", "p80_days")) == quantiles
    assert finding.payload["evidence_rows"][0]["included"]
    if scoped:
        (registered,) = repository.list(SCOPE_A)
        web_evidence = [
            item for item in result.evidence if item.document_id == registered.document_id
        ]
        assert web_evidence
        assert registered.provenance is not None
        assert all(
            item.fetch_receipt_id == registered.provenance["fetch_receipt_id"]
            for item in web_evidence
        )
        assert all(Verifier(docs).verify(item).verified for item in web_evidence)
        other_fetch = scoped_fetch(request, SCOPE_B)
        assert other_fetch is not None
        assert isinstance(
            await other_fetch.fetch(
                FetchTarget(snapshot_page_id="SYN-PAGE"), purpose="verify_candidate"
            ),
            FetchRefused,
        )
        assert not repository.list(SCOPE_B)
    else:
        assert any(evidence.document_id == DOC_B for evidence in result.evidence)
    assert all(evidence.verified for evidence in result.evidence)

    archive.write_bytes(b"changed capture")
    with pytest.raises(ValueError, match="archive failed hash validation"):
        FetchGateway.from_stored_snapshot(
            stored,
            root=tmp_path,
            policies={},
            ledger=FakeFetchReceiptRepo(),
            register_web=register_web,
            clock=harness.clock.now,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("signed_spread", "mode"), [(True, "pipeline"), (False, "pipeline"), (False, "agentic")]
)
async def test_quote_only_estimate_requires_configured_spread(
    signed_spread: bool, mode: Literal["pipeline", "agentic"]
) -> None:
    task = {
        "items": [
            {
                "item_id": "SYN-LT",
                "equipment_class": "generator_diesel",
                "equipment_subclass": "generator_diesel",
                "rating": {"value": 2000, "unit": "kW"},
                "quantity": 1,
                "quote_refs": [{"document_id": DOC_A}],
            }
        ],
        "ship_to_region": {"country": "US", "postal_code": "20101"},
        "accept_default_milestones": True,
    }
    documents = [DOC_A, DOC_B, "D-C"]
    if not signed_spread:
        task["items"][0]["quote_refs"] = [{"document_id": doc_id} for doc_id in documents]
    harness = make_context(task)
    validity = harness.clock.now().date().isoformat()
    harness = make_context(
        task,
        texts={
            DOC_A: (
                SCOPE_A,
                (
                    "Delivery in 12 weeks from order to site.\n"
                    f"Valid until: {validity}\nQuantity: 1\nTerms: DAP"
                ),
            ),
            DOC_B: (SCOPE_A, "Estimated delivery in 16 weeks from order to site."),
            "D-C": (SCOPE_A, "Estimated delivery in 20 weeks from order to site."),
        },
    )
    rulepack = RulePackView.load(Path("config/rulepacks/lead_time.yaml"))
    if signed_spread:
        rulepack = replace(rulepack, values={**rulepack.values, "quote_slip_default": 0.15})
    ctx = replace(
        harness.ctx,
        mode=mode,
        specialist_id="lead_time_prediction",
        tool="lead_time.estimate_lead_time",
        rulepack=rulepack,
        request=harness.ctx.request.model_copy(
            update={"document_ids": [DOC_A] if signed_spread else documents}
        ),
    )
    result = await LeadTimeSpecialist().run(ctx.tool, ctx.request, ctx)
    assert not result.errors
    if signed_spread:
        (finding,) = result.findings
        assert finding.payload["p50_days"] == 84
        assert finding.payload["p80_days"] == 97
        assert result.evidence
        assert all(item.verified for item in result.evidence)
    else:
        assert result.status == "abstained"
        assert "Lead-time estimate skipped" in result.summary
        assert not result.checks_run
        assert not result.findings
        assert not result.open_items
        assert not result.handoff_requests
        assert not result.evidence


@pytest.mark.asyncio
async def test_conflicting_quotes_release_distinct_scenarios() -> None:
    task = {
        "items": [
            {
                "item_id": "SYN-LT",
                "equipment_class": "generator_diesel",
                "equipment_subclass": "generator_diesel",
                "rating": {"value": 2000, "unit": "kW"},
                "quantity": 1,
                "quote_refs": [{"document_id": DOC_A}, {"document_id": DOC_B}],
            }
        ],
        "ship_to_region": {"country": "US", "postal_code": "20101"},
        "accept_default_milestones": True,
    }
    validity = make_context(task).clock.today().isoformat()
    harness = make_context(
        task,
        texts={
            DOC_A: (
                SCOPE_A,
                f"Delivery in 10 weeks from order to site.\n"
                f"Valid until: {validity}\nQuantity: 1\nTerms: DAP",
            ),
            DOC_B: (
                SCOPE_B,
                f"Delivery in 16 weeks from order to site.\n"
                f"Valid until: {validity}\nQuantity: 1\nTerms: DAP",
            ),
        },
    )
    rules = RulePackView.load(Path("config/rulepacks/lead_time.yaml"))
    rules = replace(
        rules,
        values={**rules.values, "quote_slip_default": 0.15, "a2_c1_quote_conflict_ratio": 1.5},
    )
    ctx = replace(
        harness.ctx,
        specialist_id="lead_time_prediction",
        tool="lead_time.estimate_lead_time",
        rulepack=rules,
        request=harness.ctx.request.model_copy(update={"document_ids": [DOC_A, DOC_B]}),
    )
    result = await LeadTimeSpecialist().run(ctx.tool, ctx.request, ctx)
    assert result.status == "needs_human", result.errors
    scenarios = [item for item in result.findings if item.type == "lead_time.lead_time_estimate"]
    assert {item.payload["p50_days"] for item in scenarios} == {70, 112}
    assert len({item.subject_key for item in scenarios}) == 2
    assert all(item.payload["scenario_quote_id"] for item in scenarios)
    (conflict,) = [item for item in result.findings if item.type == "lead_time.quote_conflict"]
    assert {row["estimate_finding_id"] for row in conflict.payload["scenarios"]} == {
        item.finding_id for item in scenarios
    }
    assert any(item.reason_code == "VALUE_CONFLICT" for item in result.open_items)
    assert all(evidence.verified for evidence in result.evidence)


@pytest.mark.asyncio
@pytest.mark.parametrize("explicit_lag", [False, True])
async def test_quote_clock_bridges_only_a_supplied_fixed_approval_lag(explicit_lag: bool) -> None:
    task: dict[str, object] = {
        "items": [
            {
                "item_id": "SYN-LT",
                "equipment_class": "generator_diesel",
                "equipment_subclass": "generator_diesel",
                "rating": {"value": 2000, "unit": "kW"},
                "quantity": 1,
                "quote_refs": [{"document_id": DOC_A}],
            }
        ],
        "ship_to_region": {"country": "US", "postal_code": "20101"},
        "accept_default_milestones": True,
    }
    if explicit_lag:
        task["approval_lag_days"] = {"p50": 14, "p80": 14}
    validity = make_context(task).clock.today().isoformat()
    harness = make_context(
        task,
        texts={
            DOC_A: (
                SCOPE_A,
                "Delivery in 12 weeks after approved drawings to site.\n"
                f"Valid until: {validity}\nQuantity: 1\nTerms: DAP",
            ),
        },
    )
    rules = RulePackView.load(Path("config/rulepacks/lead_time.yaml"))
    ctx = replace(
        harness.ctx,
        specialist_id="lead_time_prediction",
        tool="lead_time.estimate_lead_time",
        rulepack=replace(rules, values={**rules.values, "quote_slip_default": 0.15}),
        request=harness.ctx.request.model_copy(update={"document_ids": [DOC_A]}),
    )
    result = await LeadTimeSpecialist().run(ctx.tool, ctx.request, ctx)
    if explicit_lag:
        (finding,) = result.findings
        assert finding.payload["p50_days"] == 98
        assert finding.payload["stages"][0]["stage"] == "APPROVAL"
        assert finding.payload["stages"][0]["p50_days"] == 14
        assert finding.payload["conversions"][0]["days_added"] == 14
        assert all(item.verified for item in result.evidence)
    else:
        assert result.status == "needs_human"
        assert not result.findings
