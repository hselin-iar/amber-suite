"""Recorded-replay mechanism for fixtures/llm/<specialist>/ (DOC4 A5, SP3)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from amber.core.llm import RecordingTransport, ReplayMismatch, ReplayTransport
from tests.unit.llm.record_contract_replay import (
    FIXTURE,
    gateway_over,
    record,
    run_scenario,
    scripted_server,
)

pytestmark = pytest.mark.asyncio


async def test_record_then_replay_returns_identical_chat_result(tmp_path: Path) -> None:
    path = tmp_path / "chat.json"
    recorded = await record(path)
    replayer = ReplayTransport.load(path)

    replayed = await run_scenario(gateway_over(replayer))

    assert replayed == recorded
    assert replayed.parsed == {"door": "D1", "minutes": 90}
    assert replayer.remaining == 0


async def test_committed_replay_returns_the_live_chat_result() -> None:
    live = await run_scenario(gateway_over(scripted_server().transport()))
    replayed = await run_scenario(gateway_over(ReplayTransport.load(FIXTURE)))
    assert replayed == live


async def test_a_changed_request_is_a_replay_mismatch(tmp_path: Path) -> None:
    path = tmp_path / "chat.json"
    await record(path)
    gateway = gateway_over(ReplayTransport.load(path))
    with pytest.raises(ReplayMismatch, match="messages"):
        await gateway.chat("strong", [{"role": "user", "content": "different"}], ctx=_ctx())


async def test_replay_past_the_end_is_a_mismatch(tmp_path: Path) -> None:
    path = tmp_path / "chat.json"
    await record(path)
    gateway = gateway_over(ReplayTransport.load(path))
    await run_scenario(gateway)
    with pytest.raises(ReplayMismatch, match="no recorded interaction"):
        await run_scenario(gateway)


async def test_replay_file_format_and_no_secrets() -> None:
    raw = FIXTURE.read_text()
    data = json.loads(raw)
    assert data["format"] == "amber.llm.replay/1"
    assert data["specialist"] == "gateway"
    (interaction,) = data["interactions"]
    assert interaction["request"]["path"] == "/v1/chat/completions"
    assert "headers" not in interaction["request"]
    assert "test-key" not in raw
    assert "authorization" not in raw.lower()


async def test_recording_passes_responses_through_unchanged(tmp_path: Path) -> None:
    server = scripted_server()
    recorder = RecordingTransport(server.transport())
    result = await run_scenario(gateway_over(recorder))
    assert result.text == '{"door": "D1", "minutes": 90}'
    assert len(recorder.interactions) == 1


def _ctx():
    from tests.unit.llm.helpers import FakeCtx

    return FakeCtx()
