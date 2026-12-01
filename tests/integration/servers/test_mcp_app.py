"""MCP servers from the registry, in process (DOC3-overall §3.10). The MCP Inspector `--cli`
smoke over stdio is `tests/integration/servers/mcp_inspector_smoke.py` (run by hand, A8)."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest
from mcp import Client, types

from amber.servers.auth import Principal
from amber.servers.errors import is_error
from amber.servers.mcp_app import GET_RESULT, SUITE_SERVER, build_server, build_servers
from tests.integration.coordinator.demo import DEMO_PRINCIPAL, build, golden_inputs
from tests.integration.coordinator.harness import OPERATOR, ChainToy, request


def test_one_server_per_specialist_plus_suite() -> None:
    coord, _ = build()
    assert set(build_servers(coord, DEMO_PRINCIPAL)) == {
        SUITE_SERVER,
        "amber-bid-leveling",
        "amber-lead-time-prediction",
        "amber-schedule-delivery-risk",
    }


def test_list_and_call_each_tool_with_its_golden_input() -> None:
    async def scenario() -> None:
        coord, _ = build()
        golden = golden_inputs()
        for name, server in build_servers(coord, DEMO_PRINCIPAL).items():
            async with Client(server) as client:
                listed = await client.list_tools()
                names = [t.name for t in listed.tools]
                assert GET_RESULT in names
                for tool in listed.tools:
                    assert tool.output_schema is not None
                    assert tool.input_schema["type"] == "object"
                for tool_name in (n for n in names if n != GET_RESULT):
                    result = await client.call_tool(tool_name, golden[tool_name])
                    env = result.structured_content
                    assert isinstance(env, dict)
                    # the text duplicate carries the same envelope
                    first = result.content[0]
                    assert isinstance(first, types.TextContent)
                    assert json.loads(first.text) == env
                    # only `error` sets isError
                    assert result.is_error == (env["status"] == "error"), (name, tool_name)
                    again = await client.call_tool(GET_RESULT, {"result_id": env["result_id"]})
                    assert again.structured_content == env

    asyncio.run(scenario())


def test_suite_assess_package_runs_the_chain_template() -> None:
    async def scenario() -> Any:
        coord, _ = build()
        golden = golden_inputs()
        async with Client(build_server(coord, DEMO_PRINCIPAL, specialist=None)) as client:
            return await client.call_tool("suite.assess_package", golden["suite.assess_package"])

    suite = asyncio.run(scenario())
    # Large plan: bid leveling ran; its handoffs wait for the operator. Not an MCP error.
    assert suite.structured_content["status"] == "needs_human"
    assert suite.is_error is False


@pytest.mark.parametrize(
    "status", ["complete", "partial", "abstained", "needs_human", "blocked", "error"]
)
def test_only_error_sets_is_error(status: str) -> None:
    coord, _ = build()
    env = asyncio.run(
        coord.run(
            request(),
            access=OPERATOR,
            specialist="lead_time_prediction",
            tool="lead_time.read_value",
        )
    )
    assert is_error(env.model_copy(update={"status": status})) is (status == "error")


def test_access_comes_from_the_principal_not_the_arguments() -> None:
    async def scenario() -> None:
        coord, _ = build()
        args = golden_inputs()["bid_leveling.level_bids"] | {
            "access": {"roles": ["admin"], "price_view": True},
            "caller": "someone-else",
        }
        async with Client(build_server(coord, DEMO_PRINCIPAL, specialist="bid_leveling")) as client:
            r = await client.call_tool("bid_leveling.level_bids", args)
        assert r.is_error is False
        bl = coord.registry["bid_leveling"]
        assert issubclass(bl, ChainToy)
        ctx = bl.contexts[-1]
        assert ctx.access.price_view is False
        assert ctx.request.caller == DEMO_PRINCIPAL.caller

    asyncio.run(scenario())


def test_a_caller_without_the_role_gets_an_error_result() -> None:
    async def scenario() -> Any:
        coord, _ = build()
        viewer = Principal(caller="console", roles=("viewer",))
        async with Client(build_server(coord, viewer, specialist="bid_leveling")) as client:
            return await client.call_tool(
                "bid_leveling.level_bids", golden_inputs()["bid_leveling.level_bids"]
            )

    r = asyncio.run(scenario())
    assert r.is_error is True


def test_output_schema_is_stripped_for_2025_11_25_callers() -> None:
    coord, _ = build()
    server = build_server(coord, DEMO_PRINCIPAL, specialist="bid_leveling")
    entry = server._request_handlers["tools/list"]  # pyright: ignore[reportPrivateUsage]
    handler: Any = entry.handler

    async def listed(version: str) -> types.ListToolsResult:
        return await handler(SimpleNamespace(protocol_version=version), None)

    legacy = asyncio.run(listed("2025-11-25"))
    modern = asyncio.run(listed("2026-07-28"))
    assert all(t.output_schema is None for t in legacy.tools)
    assert all(t.output_schema is not None for t in modern.tools)
