from dataclasses import replace
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from warcio.statusandheaders import StatusAndHeaders  # pyright: ignore[reportMissingTypeStubs]
from warcio.warcwriter import WARCWriter  # pyright: ignore[reportMissingTypeStubs]

from amber.core.fetch.fetch_snapshot import SnapshotPage, SnapshotRepo
from amber.core.fetch.gateway import FetchGateway
from amber.core.fetch.receipts import content_hash
from amber.core.fetch.terms import SourcePolicy
from amber.core.llm import ReplayTransport
from amber.core.specialist import RulePackView
from amber.specialists.lead_time.adapters.sources_registry import load_sources_registry
from amber.specialists.lead_time.specialist import LeadTimeSpecialist
from tests.fakes.fake_fetch_receipt_repo import FakeFetchReceiptRepo
from tests.integration.lead_time.test_pipeline_model_replay import WORKED_EXAMPLE_FIXTURE
from tests.integration.toy.replays import gateway_over
from tests.integration.toy.toy import DOC_A, DOC_B, SCOPE_A, SCOPE_B, make_context


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("with_quote", "quantiles"),
    [(True, (420, 456, 519)), (False, (420, 504, 567))],
)
async def test_estimate_pools_verified_reference_ranges(
    with_quote: bool,
    quantiles: tuple[int, int, int],
    tmp_path: Path,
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
        llm=gateway_over(ReplayTransport.load(WORKED_EXAMPLE_FIXTURE), "cloud")
        if with_quote
        else None,
    )
    source = load_sources_registry(Path("config/sources.yaml"))[0]
    assert source.url
    text = harness.ctx.docs.page(DOC_B, 1).text
    body = text.encode()
    archive = tmp_path / "synthetic-reference.warc"
    capture_id = "<urn:uuid:00000000-0000-0000-0000-000000000007>"
    with archive.open("wb") as stream:
        writer = WARCWriter(stream, gzip=False)
        headers = StatusAndHeaders("200 OK", [("Content-Type", "text/plain")], protocol="HTTP/1.1")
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
    fetch = FetchGateway(
        mode="OFFLINE_SNAPSHOT",
        policies={
            host: SourcePolicy(
                host=host,
                source_id=source.source_id,
                terms_checked_at=source.terms_checked_at,
                automation_allowed=source.automation_allowed,
                storage_allowed=True,
            )
        },
        snapshots=SnapshotRepo(
            [
                SnapshotPage(
                    page_id="SYN-PAGE",
                    source_id=source.source_id,
                    url=source.url,
                    title="Synthetic",
                    text=text,
                    path=archive,
                    warc_record_id=capture_id,
                    fetched_at=harness.clock.now(),
                    content_hash=content_hash(body),
                    robots="allowed",
                )
            ]
        ),
        snapshot_id="SYN-ESTIMATE",
        ledger=FakeFetchReceiptRepo(),
        register_web=register_web,
        clock=harness.clock.now,
    )
    rulepack = RulePackView.load(Path("config/rulepacks/lead_time.yaml"))
    rulepack = replace(rulepack, values={**rulepack.values, "rank_weights": {"R1": 1.0}})
    ctx = replace(
        harness.ctx,
        specialist_id="lead_time_prediction",
        tool="lead_time.estimate_lead_time",
        fetch=fetch,
        rulepack=rulepack,
        request=harness.ctx.request.model_copy(update={"snapshot_id": "SYN-ESTIMATE"}),
    )
    result = await LeadTimeSpecialist().run(ctx.tool, ctx.request, ctx)
    assert not result.errors
    (finding,) = result.findings
    assert tuple(finding.payload[key] for key in ("p10_days", "p50_days", "p80_days")) == quantiles
    assert finding.payload["evidence_rows"][0]["included"]
    assert any(evidence.document_id == DOC_B for evidence in result.evidence)
    assert all(evidence.verified for evidence in result.evidence)


@pytest.mark.asyncio
@pytest.mark.parametrize("signed_spread", [True, False])
async def test_quote_only_estimate_requires_configured_spread(signed_spread: bool) -> None:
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
            )
        },
    )
    rulepack = RulePackView.load(Path("config/rulepacks/lead_time.yaml"))
    if signed_spread:
        rulepack = replace(rulepack, values={**rulepack.values, "quote_slip_default": 0.15})
    ctx = replace(
        harness.ctx,
        specialist_id="lead_time_prediction",
        tool="lead_time.estimate_lead_time",
        rulepack=rulepack,
        request=harness.ctx.request.model_copy(update={"document_ids": [DOC_A]}),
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
        assert result.status == "needs_human"
        assert not result.findings
