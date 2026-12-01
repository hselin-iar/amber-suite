"""MCP servers: one per registered specialist plus `amber-suite` (DOC2-overall §2.7; §3.10).

Tools are generated from the registry: `inputSchema` is the `Request` schema with `task` typed as
the tool's task model, `outputSchema` the `Envelope` schema (stripped for callers that negotiated
protocol 2025-11-25). A call answers with `structuredContent` (the envelope) and the same JSON as
text; only an envelope with status `error` sets `isError`. Every server also has the shared
`get_result(result_id)`; `amber-suite` has the plan templates (`suite.assess_package`).
The caller's `Principal` is fixed per server process (stdio: one process per caller); its access
is set on every request server-side, never taken from the arguments.

Run over stdio:
    python -m amber.servers.mcp_app --factory <module:function> --server amber-suite
where the factory returns `(Coordinator, Principal)` (the composition root; the demo's lives in
`tests/integration/coordinator/demo.py`).
"""

from __future__ import annotations

import argparse
import importlib
import json
from collections.abc import Callable
from typing import Any

import anyio
from mcp import types
from mcp.server.lowlevel.server import Server
from mcp.server.stdio import stdio_server
from pydantic import BaseModel, ValidationError, create_model

from amber.core.contract.base import SCHEMA_VERSION
from amber.core.contract.envelope import Envelope, Request
from amber.core.coordinator import PLAN_TEMPLATES, Coordinator
from amber.core.coordinator.api import ToolRef
from amber.servers.auth import Principal, access_for, bind_caller
from amber.servers.errors import from_exception, is_error

__all__ = [
    "GET_RESULT",
    "LEGACY_NO_OUTPUT_SCHEMA",
    "SUITE_SERVER",
    "build_server",
    "build_servers",
    "server_name",
]

SUITE_SERVER = "amber-suite"
GET_RESULT = "get_result"
LEGACY_NO_OUTPUT_SCHEMA = frozenset({"2025-11-25"})
"""Protocol versions whose callers get tools without `outputSchema` (§3.10)."""


def server_name(specialist_id: str) -> str:
    return "amber-" + specialist_id.replace("_", "-")


def _request_model(name: str, task_model: type[BaseModel] | None) -> type[BaseModel]:
    title = "".join(p.title() for p in name.replace(".", "_").split("_")) + "Request"
    if task_model is None:
        return create_model(title, __base__=Request)
    return create_model(title, __base__=Request, task=(task_model, ...))


_ENVELOPE_SCHEMA: dict[str, Any] = Envelope.model_json_schema(mode="serialization")
_GET_RESULT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"result_id": {"type": "string"}},
    "required": ["result_id"],
    "additionalProperties": False,
}


def _envelope_result(env: Envelope) -> types.CallToolResult:
    body = env.model_dump(mode="json")
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=json.dumps(body, sort_keys=True))],
        structured_content=body,
        is_error=is_error(env),
    )


def _error_result(exc: BaseException) -> types.CallToolResult:
    err = from_exception(exc)
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=json.dumps(err.body(), sort_keys=True))],
        is_error=True,
    )


def build_server(
    coordinator: Coordinator, principal: Principal, *, specialist: str | None
) -> Server[Any]:
    """`specialist=None` builds `amber-suite`."""
    runnable: dict[str, tuple[str | None, type[BaseModel], str]] = {}
    if specialist is None:
        for name in sorted(PLAN_TEMPLATES):
            runnable[name] = (None, _request_model(name, None), f"Plan template {name}.")
    else:
        refs: list[ToolRef] = coordinator.tools(specialist)
        for ref in refs:
            runnable[ref.tool] = (
                ref.specialist,
                _request_model(ref.tool, ref.entry.task_model),
                ref.entry.description,
            )

    async def list_tools(
        ctx: Any, params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        legacy = getattr(ctx, "protocol_version", None) in LEGACY_NO_OUTPUT_SCHEMA
        tools = [
            types.Tool(
                name=name,
                description=description,
                input_schema=model.model_json_schema(),
                output_schema=None if legacy else _ENVELOPE_SCHEMA,
            )
            for name, (_, model, description) in runnable.items()
        ]
        tools.append(
            types.Tool(
                name=GET_RESULT,
                description="Get a stored result envelope by result_id.",
                input_schema=_GET_RESULT_SCHEMA,
                output_schema=None if legacy else _ENVELOPE_SCHEMA,
            )
        )
        return types.ListToolsResult(tools=tools)

    async def call_tool(ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
        args = dict(params.arguments or {})
        try:
            if params.name == GET_RESULT:
                principal.require("viewer")
                env = coordinator.result(str(args.get("result_id", "")), access_for(principal))
                if env is None:
                    raise LookupError(f"no result {args.get('result_id')!r}")
                return _envelope_result(env)
            found = runnable.get(params.name)
            if found is None:
                raise LookupError(f"unknown tool {params.name!r}")
            target, model, _ = found
            principal.require("caller")
            body = model.model_validate(args)
            request = Request.model_validate(bind_caller(body.model_dump(mode="json"), principal))
            env = await coordinator.run(
                request, access=access_for(principal), specialist=target, tool=params.name
            )
            return _envelope_result(env)
        except (ValidationError, PermissionError) as exc:
            return _error_result(exc)
        except LookupError as exc:
            return types.CallToolResult(
                content=[types.TextContent(type="text", text=str(exc))], is_error=True
            )

    name = SUITE_SERVER if specialist is None else server_name(specialist)
    return Server(
        name,
        version=SCHEMA_VERSION,
        instructions="Amber specialist tools. Results are envelopes; read evidence by id.",
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )


def build_servers(coordinator: Coordinator, principal: Principal) -> dict[str, Server[Any]]:
    servers = {SUITE_SERVER: build_server(coordinator, principal, specialist=None)}
    for sid in sorted(coordinator.registry):
        servers[server_name(sid)] = build_server(coordinator, principal, specialist=sid)
    return servers


def _load_factory(spec: str) -> Callable[[], tuple[Coordinator, Principal]]:
    module, _, attr = spec.partition(":")
    factory = getattr(importlib.import_module(module), attr)
    if not callable(factory):
        raise TypeError(f"{spec} is not callable")
    return factory  # type: ignore[no-any-return]


async def _serve_stdio(server: Server[Any]) -> None:
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Amber MCP server over stdio.")
    parser.add_argument(
        "--factory", required=True, help="module:function -> (Coordinator, Principal)"
    )
    parser.add_argument("--server", default=SUITE_SERVER, help="server name, e.g. amber-suite")
    args = parser.parse_args(argv)
    coordinator, principal = _load_factory(args.factory)()
    servers = build_servers(coordinator, principal)
    if args.server not in servers:
        parser.error(f"unknown server {args.server!r}; have {sorted(servers)}")
    anyio.run(_serve_stdio, servers[args.server])


if __name__ == "__main__":
    main()
