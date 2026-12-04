"""A per-unit ModelUnavailable in a specialist that does not isolate it (bid_leveling's per-bidder
`draft` units run in a TaskGroup) reaches the shell as an ExceptionGroup and is still mapped to
MODEL_UNAVAILABLE, never `other` (core/errors.py group unwrap)."""

from __future__ import annotations

import asyncio

from amber.core.contract.registries import ErrorCode
from amber.core.llm import LLMGateway
from amber.core.llm.egress_stub import StubEgressGuard, stub_http_client_factory
from amber.specialists.bid_leveling import BidLevelingSpecialist
from tests.integration.bid_leveling.replays import run_scenario
from tests.unit.llm.fake_openai import FakeOpenAIServer
from tests.unit.llm.helpers import ENV, counter_ids, fixed_clock, standard_models


def test_bid_leveling_per_unit_model_unavailable_maps_to_model_unavailable() -> None:
    assert BidLevelingSpecialist.isolate_model_unavailable is False
    server = FakeOpenAIServer()
    down = LLMGateway(
        standard_models(),
        "private",
        get_http_client=stub_http_client_factory(StubEgressGuard(), server.transport()),
        health=lambda entry: False,
        environ=ENV,
        clock=fixed_clock(),
        new_id=counter_ids(),
    )
    env, _ = asyncio.run(run_scenario("draft_pack_cg2", down))
    assert env.status == "error"
    (error,) = env.errors
    assert error.code == ErrorCode.MODEL_UNAVAILABLE
    assert error.retryable is True
    assert error.message.startswith("ModelUnavailable: mid: local model")
    assert server.requests == []
