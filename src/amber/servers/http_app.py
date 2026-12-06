"""FastAPI app: routes generated from the specialist registry (DOC2-overall §2.7, §2.14, §2.15 C).

Every handler is: authenticate -> validate -> `coordinator.run` / `.control` / a read -> serialise.
No domain logic lives here (import-linter `servers-no-domain-logic`), and specialists never edit
this file: a registered specialist's tools appear as `POST /v1/{specialist}/{tool}` with the tool's
own task model in the request body schema (§3.12 hot spot 5).

Routes built here:
  POST /v1/{specialist}/{tool}                 run a tool            role: caller
  POST /v1/suite/{template}                    run a plan template   role: caller
  GET  /v1/results/{result_id}                 envelope              role: viewer
  GET  /v1/runs/{run_id}/events                SSE (id=seq, Last-Event-ID, 15 s heartbeat)
  GET  /v1/runs/{run_id}/state?at_seq=N        server-side fold      role: viewer
  POST /v1/controls                            control command       role: operator
  GET  /v1/profile · GET /v1/health
NOTE: this module deliberately has no `from __future__ import annotations`: FastAPI reads the
per-tool body models from the handlers' real annotations.
"""

import inspect
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, Query
from fastapi import Request as HttpRequest
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, create_model

from amber.core.contract.base import SCHEMA_VERSION
from amber.core.contract.envelope import Envelope, Request
from amber.core.contract.registries import ErrorCode
from amber.core.coordinator import PLAN_TEMPLATES, ControlCommand, ControlResult, Coordinator
from amber.core.coordinator.api import ResultAccessDenied, ToolRef
from amber.core.events.sse import HEARTBEAT_S, resume_point, stream
from amber.servers.auth import (
    ApiKeys,
    AuthError,
    Principal,
    access_for,
    bind_caller,
    key_from_headers,
)
from amber.servers.errors import ApiError, from_exception

__all__ = ["ErrorBody", "Health", "ProfileInfo", "create_app"]

ROLE_CALLER, ROLE_VIEWER, ROLE_OPERATOR = "caller", "viewer", "operator"


class ErrorBody(BaseModel):
    code: str
    message: str
    field: str | None
    retryable: bool


class Health(BaseModel):
    status: str
    schema_version: str
    specialists: list[str]
    active_runs: int
    """Runs not finished yet; a host profile switch waits for 0 (DOC3-private_deployment)."""


class ProfileInfo(BaseModel):
    id: str
    hash: str
    kind: str
    web_mode: str
    location_policy: str
    handoff_gate: str


def _body_model(ref: ToolRef) -> type[BaseModel]:
    """`Request` with `task` typed as the tool's task model (for validation and OpenAPI)."""
    name = "".join(p.title() for p in ref.tool.replace(".", "_").split("_")) + "Request"
    return create_model(
        name,
        __base__=Request,
        task=(ref.entry.task_model, ...),
    )


def _template_body(name: str) -> type[BaseModel]:
    return create_model(
        "".join(p.title() for p in name.replace(".", "_").split("_")) + "Request",
        __base__=Request,
    )


def _with_body(handler: Callable[..., Any], model: type[BaseModel]) -> None:
    """Type the handler's `body` parameter as the generated per-tool model (FastAPI reads the
    signature to validate the body and to write the OpenAPI schema)."""
    sig = inspect.signature(handler)
    params = [
        p.replace(annotation=model) if p.name == "body" else p for p in sig.parameters.values()
    ]
    handler.__signature__ = sig.replace(parameters=params)  # type: ignore[attr-defined]


def create_app(
    coordinator: Coordinator, keys: ApiKeys, *, heartbeat_s: float = HEARTBEAT_S
) -> FastAPI:
    app = FastAPI(
        title="Amber Specialist Suite",
        version=SCHEMA_VERSION,
        description="Specialist tools, suite plans, results, run events and controls.",
        responses={
            400: {"model": ErrorBody, "description": "SCHEMA_INVALID"},
            401: {"model": ErrorBody},
            403: {"model": ErrorBody},
            404: {"model": ErrorBody},
        },
    )

    @app.exception_handler(ApiError)
    async def _api_error(_: HttpRequest, exc: ApiError) -> JSONResponse:
        return JSONResponse(exc.body(), status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def _invalid(_: HttpRequest, exc: RequestValidationError) -> JSONResponse:
        first: dict[str, Any] = dict(exc.errors()[0]) if exc.errors() else {"loc": (), "msg": ""}
        loc = [str(p) for p in first.get("loc", ()) if p != "body"]
        err = ApiError(
            400,
            str(ErrorCode.SCHEMA_INVALID),
            str(first.get("msg", "invalid request")),
            field="/" + "/".join(loc) if loc else None,
        )
        return JSONResponse(err.body(), status_code=400)

    @app.exception_handler(AuthError)
    async def _auth_error(_: HttpRequest, exc: AuthError) -> JSONResponse:
        err = from_exception(exc)
        return JSONResponse(err.body(), status_code=err.status)

    def principal(
        authorization: Annotated[str | None, Header()] = None,
        x_api_key: Annotated[str | None, Header()] = None,
    ) -> Principal:
        headers = {
            k: v for k, v in (("authorization", authorization), ("x-api-key", x_api_key)) if v
        }
        return keys.authenticate(key_from_headers(headers))

    async def run_tool(
        body: BaseModel, who: Principal, *, specialist: str | None, tool: str
    ) -> Envelope:
        who.require(ROLE_CALLER)
        try:
            req = Request.model_validate(bind_caller(body.model_dump(mode="json"), who))
            return await coordinator.run(
                req, access=access_for(who), specialist=specialist, tool=tool
            )
        except Exception as exc:
            raise from_exception(exc) from exc

    # --- generated tool routes ------------------------------------------------------------------

    def add_tool_route(ref: ToolRef) -> None:
        Body = _body_model(ref)
        short = ref.tool.split(".", 1)[-1]

        async def handler(
            body: BaseModel, who: Annotated[Principal, Depends(principal)]
        ) -> Envelope:
            return await run_tool(body, who, specialist=ref.specialist, tool=ref.tool)

        _with_body(handler, Body)

        app.post(
            f"/v1/{ref.specialist}/{short}",
            response_model=Envelope,
            name=ref.tool,
            summary=ref.entry.description,
            tags=[ref.specialist],
            operation_id=ref.tool.replace(".", "__"),
        )(handler)

    for ref in coordinator.tools():
        add_tool_route(ref)

    def add_template_route(name: str) -> None:
        Body = _template_body(name)

        async def handler(
            body: BaseModel, who: Annotated[Principal, Depends(principal)]
        ) -> Envelope:
            return await run_tool(body, who, specialist=None, tool=name)

        _with_body(handler, Body)

        app.post(
            f"/v1/suite/{name.split('.', 1)[-1]}",
            response_model=Envelope,
            name=name,
            tags=["suite"],
            operation_id=name.replace(".", "__"),
        )(handler)

    for name in sorted(PLAN_TEMPLATES):
        add_template_route(name)

    # --- reads ------------------------------------------------------------------------------------

    @app.get("/v1/results/{result_id}", response_model=Envelope, tags=["results"])
    async def get_result(result_id: str, who: Annotated[Principal, Depends(principal)]) -> Envelope:
        who.require(ROLE_VIEWER)
        try:
            env = coordinator.result(result_id, access_for(who))
        except ResultAccessDenied as exc:
            raise ApiError(403, str(ErrorCode.POLICY_BLOCKED), str(exc)) from exc
        if env is None:
            raise ApiError(404, "NOT_FOUND", f"no result {result_id!r}")
        return env

    @app.get(
        "/v1/runs/{run_id}/events",
        tags=["runs"],
        response_class=StreamingResponse,
        responses={200: {"content": {"text/event-stream": {}}}},
    )
    async def run_events(
        run_id: str,
        who: Annotated[Principal, Depends(principal)],
        after_seq: Annotated[int | None, Query(ge=0)] = None,
        last_event_id: Annotated[str | None, Header()] = None,
    ) -> StreamingResponse:
        who.require(ROLE_VIEWER)
        if coordinator.live(run_id) is None and not coordinator.log.list(run_id):
            raise ApiError(404, "NOT_FOUND", f"no run {run_id!r}")
        start = resume_point(last_event_id, after_seq)
        return StreamingResponse(
            stream(coordinator.log, run_id, after_seq=start, heartbeat_s=heartbeat_s),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/v1/runs/{run_id}/state", tags=["runs"])
    async def run_state(
        run_id: str,
        who: Annotated[Principal, Depends(principal)],
        at_seq: Annotated[int | None, Query(ge=0)] = None,
    ) -> dict[str, Any]:
        who.require(ROLE_VIEWER)
        if coordinator.live(run_id) is None and not coordinator.log.list(run_id):
            raise ApiError(404, "NOT_FOUND", f"no run {run_id!r}")
        return coordinator.state(run_id, at_seq)

    @app.post("/v1/controls", response_model=ControlResult, tags=["controls"])
    async def controls(
        cmd: ControlCommand, who: Annotated[Principal, Depends(principal)]
    ) -> ControlResult:
        return await coordinator.control(cmd, actor=who.actor, roles=who.roles)

    @app.get("/v1/profile", response_model=ProfileInfo, tags=["runtime"])
    async def profile(who: Annotated[Principal, Depends(principal)]) -> ProfileInfo:
        who.require(ROLE_VIEWER)
        p = coordinator.wiring.profile(coordinator.active_profile)
        return ProfileInfo(
            id=p.id,
            hash=p.hash,
            kind=p.kind,
            web_mode=p.web_mode,
            location_policy=p.location_policy,
            handoff_gate=p.handoff_gate,
        )

    @app.get("/v1/health", response_model=Health, tags=["runtime"])
    async def health() -> Health:
        return Health(
            status="ok",
            schema_version=SCHEMA_VERSION,
            specialists=sorted(coordinator.registry),
            active_runs=coordinator.active_runs,
        )

    return app
