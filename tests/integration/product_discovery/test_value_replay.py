import asyncio
import sys
from pathlib import Path

import pytest

from amber.core.contract import Finding
from amber.core.llm import LLMGateway, RecordingTransport, ReplayTransport
from tests.integration.product_discovery.test_pipeline import run_snapshot_case
from tests.integration.toy.replays import gateway_over
from tests.unit.llm.fake_openai import FakeOpenAIServer, Reply

FIXTURE = Path(__file__).resolve().parents[3] / "fixtures/llm/product_discovery/value_sample.json"


async def matrix_cell(gateway: LLMGateway) -> Finding:
    with pytest.MonkeyPatch.context() as patches:
        result, _, _, _ = await run_snapshot_case(patches, "value_sample", llm=gateway)
    assert not result.errors, result.errors
    assert all(item.verified for item in result.evidence)
    (cell,) = [item for item in result.findings if item.type == "product_discovery.matrix_cell"]
    return cell


@pytest.mark.asyncio
async def test_prose_value_uses_one_recorded_sample() -> None:
    replay = ReplayTransport.load(FIXTURE)
    assert replay.remaining == 1
    cell = await matrix_cell(gateway_over(replay, "cloud"))
    assert replay.remaining == 0
    assert cell.payload["status"] == "MET_BY_EVIDENCE"
    assert cell.payload["offered_value"]["value"] == "480"


@pytest.mark.asyncio
async def test_changed_sample_stays_unknown() -> None:
    server = FakeOpenAIServer().script(Reply(content='{"value_string":"600 V"}'))
    cell = await matrix_cell(gateway_over(server.transport(), "cloud"))
    assert cell.payload["status"] == "UNKNOWN"
    assert cell.payload["offered_value"] is None


async def record() -> None:
    server = FakeOpenAIServer().script(Reply(content='{"value_string":"480 V"}'))
    transport = RecordingTransport(server.transport())
    cell = await matrix_cell(gateway_over(transport, "cloud"))
    assert cell.payload["status"] == "MET_BY_EVIDENCE"
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    transport.save(FIXTURE, specialist="product_discovery", name="value_sample")


if __name__ == "__main__" and sys.argv[1:] == ["--record"]:
    asyncio.run(record())
