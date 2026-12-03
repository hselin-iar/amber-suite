import asyncio
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from amber.core.contract import Envelope
from amber.core.ingest import DocumentRecord
from amber.core.llm import LLMGateway, RecordingTransport, ReplayTransport
from amber.specialists.vendor_discovery.specialist import VendorDiscoverySpecialist
from tests.integration.toy.replays import gateway_over
from tests.integration.toy.toy import DOC_A, SCOPE_A, make_context
from tests.unit.llm.fake_openai import FakeOpenAIServer, Reply

FIXTURE = Path(__file__).resolve().parents[3] / "fixtures/llm/vendor_discovery/listing.json"
NAME = "Synthetic Supply"


async def run_listing(gateway: LLMGateway) -> Envelope:
    task = {
        "need": {
            "kind": "PRODUCT_CLASS",
            "equipment_class": "ats",
            "scope_summary": "Transfer switches",
        },
        "region": {"anchor": {"country": "US", "iso_3166_2": "US-VA"}},
        "roles": ["STOCKING_DISTRIBUTOR"],
        "source_classes": ["PROJECT_LIST"],
    }
    harness = make_context(task, texts={DOC_A: (SCOPE_A, f"Dealer name: {NAME}")}, llm=gateway)
    original = harness.ctx.docs.document

    def project_doc(_docs: object, doc_id: str) -> DocumentRecord:
        return replace(original(doc_id), doc_type="project_vendor_list")

    ctx = replace(
        harness.ctx,
        specialist_id="vendor_discovery",
        tool="vendor_discovery.find_vendors",
        request=harness.ctx.request.model_copy(
            update={"snapshot_id": "SYN-SNAPSHOT", "document_ids": [DOC_A]}
        ),
    )
    with pytest.MonkeyPatch.context() as patches:
        patches.setattr(type(ctx.docs), "document", project_doc)
        return await VendorDiscoverySpecialist().run(ctx.tool, ctx.request, ctx)


@pytest.mark.asyncio
async def test_labelled_listing_uses_one_recorded_extraction() -> None:
    replay = ReplayTransport.load(FIXTURE)
    assert replay.remaining == 1
    outcome = await run_listing(gateway_over(replay, "cloud"))
    assert not outcome.errors
    assert replay.remaining == 0
    (finding,) = outcome.findings
    assert finding.payload["surface_name"] == NAME
    assert all(item.verified for item in outcome.evidence)


@pytest.mark.asyncio
async def test_listing_discards_an_invented_model_name() -> None:
    server = FakeOpenAIServer().script(Reply(content='{"surface_names":["Invented Company"]}'))
    outcome = await run_listing(gateway_over(server.transport(), "cloud"))
    assert not outcome.findings
    assert not outcome.evidence


async def record() -> None:
    server = FakeOpenAIServer().script(Reply(content='{"surface_names":["Synthetic Supply"]}'))
    recorder = RecordingTransport(server.transport())
    outcome = await run_listing(gateway_over(recorder, "cloud"))
    assert len(outcome.findings) == 1, outcome
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    recorder.save(FIXTURE, specialist="vendor_discovery", name="listing")


if __name__ == "__main__" and sys.argv[1:] == ["--record"]:
    asyncio.run(record())
