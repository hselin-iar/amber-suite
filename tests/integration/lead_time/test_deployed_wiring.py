"""Deployed HTTP verification for lead_time 420/456/519 worked example (Issue #71 / #52).

Exercises the real FastAPI app (`create_app`), `Coordinator`, `ProductionRunWiring`,
`StoreDocumentRepoPort`, `SnapshotRepo`, and `FetchGateway.from_scoped_snapshot` over a real
SQLite store and WARC archive.
"""

from __future__ import annotations

import shutil
from dataclasses import replace
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest
from reportlab.pdfgen.canvas import Canvas  # pyright: ignore[reportMissingTypeStubs]
from warcio.statusandheaders import StatusAndHeaders  # pyright: ignore[reportMissingTypeStubs]
from warcio.warcwriter import WARCWriter  # pyright: ignore[reportMissingTypeStubs]

from amber.core.contract import Envelope
from amber.core.contract.registries import ErrorCode
from amber.core.coordinator import Coordinator
from amber.core.events import StoreEventLog
from amber.core.fetch.receipts import content_hash
from amber.core.ingest import OriginalStore, Provenance, register_document
from amber.core.llm import LLMGateway, ReplayTransport
from amber.core.specialist import ProfileView, RunContext
from amber.core.store import (
    SnapshotRecord,
    SnapshotRepo,
    StoreDocumentRepoPort,
    open_store,
    sqlite_url,
)
from amber.core.store import schema as t
from amber.core.wiring import CONFIG_ROOT, ProductionRunWiring
from amber.servers.auth import ApiKeys, Principal
from amber.servers.http_app import create_app
from amber.specialists.lead_time.adapters.sources_registry import load_sources_registry
from tests.integration.lead_time.test_pipeline_model_replay import WORKED_EXAMPLE_FIXTURE
from tests.integration.toy.replays import gateway_over
from tests.integration.toy.toy import profile as toy_profile
from tests.unit.deployment.dp_helpers import copy_config, read, write
from tests.unit.deployment.dp_runtime import FakeClock

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
SCOPE_ID = "SC-LT-DEPLOYED"
DOC_QUOTE = "DOC-LT-DEPLOYED-QUOTE"


def _copy_lt_config(tmp_path: Path) -> Path:
    cfg = copy_config(tmp_path)
    shutil.copy2(CONFIG_ROOT / "ingest.yaml", cfg / "ingest.yaml")
    shutil.copy2(CONFIG_ROOT / "models.yaml", cfg / "models.yaml")
    shutil.copy2(CONFIG_ROOT / "sources.yaml", cfg / "sources.yaml")
    shutil.copytree(CONFIG_ROOT / "jurisdictions", cfg / "jurisdictions")
    shutil.copy2(CONFIG_ROOT / "rulepacks" / "reviewer.yaml", cfg / "rulepacks" / "reviewer.yaml")
    lt_rulepack = read(CONFIG_ROOT / "rulepacks" / "lead_time.yaml")
    lt_rulepack["settings"]["rank_weights"] = {
        "value": {"R1": 1.0},
        "basis": "test fixture deployment weight",
    }
    write(cfg / "rulepacks" / "lead_time.yaml", lt_rulepack)
    return cfg


class _LtDeployedWiring(ProductionRunWiring):
    def __init__(self, *, replay_gw: LLMGateway, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._replay_gw = replay_gw

    def profile(self, profile_id: str) -> ProfileView:
        assert profile_id == "cloud"
        return toy_profile().model_copy(update={"flags": {"eval_mode": "pipeline"}})

    def context(self, **kwargs: Any) -> RunContext:
        return replace(super().context(**kwargs), llm=self._replay_gw)


@pytest.mark.asyncio
async def test_lead_time_420_456_519_through_deployed_endpoint(tmp_path: Path) -> None:
    cfg = _copy_lt_config(tmp_path)
    data_dir = tmp_path / "data"
    snap_dir = tmp_path / "snapshots"
    for d in (data_dir, snap_dir):
        d.mkdir(parents=True)

    store = await open_store(sqlite_url(tmp_path / "amber.db"))
    clock = FakeClock(NOW)
    try:
        await store.write(
            lambda conn: conn.execute(
                t.scope.insert().values(
                    scope_id=SCOPE_ID, project_id=SCOPE_ID, bidder_or_vendor_id=None
                )
            )
        )
        doc_repo = StoreDocumentRepoPort(store)
        originals = OriginalStore(data_dir / "originals")
        quote_pdf = tmp_path / "quote.pdf"
        canvas = Canvas(str(quote_pdf), invariant=1)
        lines = (
            "Estimated delivery: 449 days from order to site.",
            f"Valid until: {clock.today().isoformat()}",
            "Quantity: 1",
            "Terms: DAP",
        )
        for index, line in enumerate(lines):
            canvas.drawString(42, 794 - index * 16, line)
        canvas.save()
        quote_doc = register_document(
            doc_repo,
            originals,
            scope_id=SCOPE_ID,
            data=quote_pdf,
            doc_type="quote",
            document_id=DOC_QUOTE,
            provenance=Provenance(origin="synthetic", generator_version="lt-deployed", seed=1),
        )
        await store.write(lambda conn: None)

        source = load_sources_registry(cfg / "sources.yaml")[0]
        assert source.url
        assert urlsplit(source.url).hostname
        page_text = (
            "Distribution transformer lead time: 392 to 602 days "
            f"in {clock.today().year} from order to site."
        )
        body = f"<html><body><article><p>{page_text}</p></article></body></html>".encode()
        archive = snap_dir / "synthetic-reference.warc"
        capture_id = "<urn:uuid:00000000-0000-0000-0000-000000000071>"
        with archive.open("wb") as stream:
            writer = WARCWriter(stream, gzip=False)
            headers = StatusAndHeaders(
                "200 OK", [("Content-Type", "text/html")], protocol="HTTP/1.1"
            )
            record = writer.create_warc_record(  # pyright: ignore[reportUnknownMemberType]
                source.url,
                "response",
                payload=BytesIO(body),
                http_headers=headers,
                warc_headers_dict={"WARC-Record-ID": capture_id},
            )
            writer.write_record(record)  # pyright: ignore[reportUnknownMemberType]

        snapshot_id = "SYN-LT-DEPLOYED"
        await SnapshotRepo(store).add(
            SnapshotRecord(
                snapshot_id=snapshot_id,
                created_at=clock.now(),
                manifest={
                    "pages": [
                        {
                            "page_id": "SYN-PAGE-71",
                            "source_id": source.source_id,
                            "url": source.url,
                            "title": "Synthetic DOE Reference",
                            "text": page_text,
                            "path": archive.name,
                            "archive_hash": content_hash(archive.read_bytes()),
                            "warc_record_id": capture_id,
                            "fetched_at": clock.now().isoformat(),
                            "content_hash": content_hash(body),
                            "robots": "allowed",
                        }
                    ]
                },
            )
        )

        replay = ReplayTransport.load(WORKED_EXAMPLE_FIXTURE)
        assert replay.remaining == 1
        replay_gw = gateway_over(replay, "cloud")
        wiring = _LtDeployedWiring(
            replay_gw=replay_gw,
            store=store,
            config_dir=cfg,
            data_dir=data_dir,
            snapshots_dir=snap_dir,
            clock=clock,
            active_profile_id="cloud",
        )
        coord = Coordinator(wiring, log=StoreEventLog(store), active_profile="cloud")
        # Use schedule_risk follow-up context (D-7) so LT-HO-1 does not trigger a
        # same-run schedule_risk evaluation on a quote-only fixture with no schedule doc.
        keys = ApiKeys.from_plain(
            {"syn-lt-key": Principal(caller="specialist:schedule_delivery_risk", roles=("caller",))}
        )
        app = create_app(coord, keys)
        payload = {
            "schema_version": "1.0.0",
            "request_id": "REQ-LT-DEPLOYED-71",
            "correlation_id": "COR-follow_up-LT-DEPLOYED-71",
            "caller": "specialist:schedule_delivery_risk",
            "project_id": SCOPE_ID,
            "package_id": "PKG-71",
            "document_ids": [quote_doc.document_id],
            "snapshot_id": snapshot_id,
            "jurisdiction_profile_id": "us_federal_default",
            "deployment_profile_id": "cloud",
            "mode": "OFFLINE_SNAPSHOT",
            "task": {
                "items": [
                    {
                        "item_id": "SYN-LT-71",
                        "equipment_class": "other",
                        "equipment_subclass": "distribution_transformer",
                        "quantity": 1,
                        "quote_refs": [{"document_id": quote_doc.document_id}],
                        "testing": "witness_fat",
                    }
                ],
                "ship_to_region": {"country": "US", "postal_code": "20101"},
                "accept_default_milestones": True,
            },
        }
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post(
                "/v1/lead_time_prediction/estimate_lead_time",
                json=payload,
                headers={"Authorization": "Bearer syn-lt-key"},
            )
        assert response.status_code == 200, response.text
        env = Envelope.model_validate(response.json())
        # Coordinator dispatches LT-HO-2/3 same-run handoffs against ProductionRunWiring; with
        # only the DOE web snapshot seeded (no vendor registry/product catalog), downstream nodes
        # fail closed with INSUFFICIENT_EVIDENCE while the Lead Time estimate completes cleanly.
        assert env.status in {"complete", "needs_human"}, (env.status, env.errors)
        assert all(err.code == ErrorCode.INSUFFICIENT_EVIDENCE for err in env.errors), env.errors
        assert replay.remaining == 0
        (finding,) = [f for f in env.findings if f.type == "lead_time.lead_time_estimate"]
        assert tuple(finding.payload[k] for k in ("p10_days", "p50_days", "p80_days")) == (
            420,
            456,
            519,
        )
        assert finding.payload["evidence_rows"][0]["included"] is True
        lt_evidence = [ev for ev in env.evidence if ev.evidence_id in finding.evidence_ids]
        assert lt_evidence
        assert all(ev.verified for ev in env.evidence)
        assert any(ev.fetch_receipt_id for ev in lt_evidence)
        assert len(doc_repo.list(SCOPE_ID)) == 2
    finally:
        await store.stop()
        store.close()
