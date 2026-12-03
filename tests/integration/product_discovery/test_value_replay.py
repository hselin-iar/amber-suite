import asyncio
import json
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


REQUIREMENTS_FIXTURE = FIXTURE.with_name("requirements_prose.json")
_REQUIREMENT = {"parameter": "voltage", "bound": "not be less than", "value": "460", "unit": "V"}


async def assert_prose_requirement(gateway: LLMGateway, *, supported: bool) -> None:
    with pytest.MonkeyPatch.context() as patches:
        result, _, _, _ = await run_snapshot_case(patches, "requirements_prose", llm=gateway)
    assert not result.errors, result.errors
    assert all(item.verified for item in result.evidence)
    requirements = [
        f for f in result.findings if f.type == "product_discovery.requirement_extracted"
    ]
    cells = [f for f in result.findings if f.type == "product_discovery.matrix_cell"]
    if supported:
        (requirement,) = requirements
        (cell,) = cells
        assert requirement.payload["value"] == "460"
        assert requirement.payload["operator"] == ">="
        assert "shall" in requirement.payload["modal_words"]
        assert cell.payload["status"] == "MET_BY_EVIDENCE"
        (citation,) = [
            item for item in result.evidence if item.evidence_id in requirement.evidence_ids
        ]
        assert "The voltage of the unit shall not be less than 460 V" in " ".join(
            citation.quote.split()
        )
    else:
        assert result.status == "needs_human"
        assert not requirements
        assert not cells
        assert not result.handoff_requests
        (review,) = result.open_items
        assert review.reason_code == "REQUIREMENT_AMBIGUOUS"
        assert review.blocking


@pytest.mark.asyncio
async def test_prose_requirement_selects_only_the_requested_article() -> None:
    replay = ReplayTransport.load(REQUIREMENTS_FIXTURE)
    assert replay.remaining == 1
    await assert_prose_requirement(gateway_over(replay, "cloud"), supported=True)
    assert replay.remaining == 0


@pytest.mark.asyncio
async def test_changed_prose_requirement_is_not_released() -> None:
    server = FakeOpenAIServer().script(Reply(content=json.dumps({**_REQUIREMENT, "value": "600"})))
    transport = RecordingTransport(server.transport())
    await assert_prose_requirement(gateway_over(transport, "cloud"), supported=False)
    assert len(transport.interactions) == 1


@pytest.mark.asyncio
async def test_wrapped_condition_requires_review_without_model_call() -> None:
    replay = ReplayTransport.load(REQUIREMENTS_FIXTURE)
    with pytest.MonkeyPatch.context() as patches:
        result, _, _, _ = await run_snapshot_case(
            patches, "conditional_requirement", llm=gateway_over(replay, "cloud")
        )
    assert replay.remaining == 1
    assert result.status == "needs_human", result.errors
    assert not result.handoff_requests
    assert not any(f.type == "product_discovery.requirement_extracted" for f in result.findings)
    (review,) = result.open_items
    assert review.reason_code == "REQUIREMENT_AMBIGUOUS"
    assert review.blocking


async def record() -> None:
    server = FakeOpenAIServer().script(Reply(content='{"value_string":"480 V"}'))
    transport = RecordingTransport(server.transport())
    cell = await matrix_cell(gateway_over(transport, "cloud"))
    assert cell.payload["status"] == "MET_BY_EVIDENCE"
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    transport.save(FIXTURE, specialist="product_discovery", name="value_sample")


async def record_requirements() -> None:
    server = FakeOpenAIServer().script(Reply(content=json.dumps(_REQUIREMENT)))
    transport = RecordingTransport(server.transport())
    await assert_prose_requirement(gateway_over(transport, "cloud"), supported=True)
    transport.save(REQUIREMENTS_FIXTURE, specialist="product_discovery", name="requirements_prose")


if __name__ == "__main__":
    if sys.argv[1:] == ["--record"]:
        asyncio.run(record())
    elif sys.argv[1:] == ["--record-requirements"]:
        asyncio.run(record_requirements())
