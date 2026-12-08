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

import base64
import inspect
import json
from collections.abc import Callable, Mapping
from typing import Annotated, Any, cast

from fastapi import Depends, FastAPI, Header, Query
from fastapi import Request as HttpRequest
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, create_model
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from amber.core.contract.base import SCHEMA_VERSION
from amber.core.contract.envelope import Envelope, Request
from amber.core.contract.registries import ErrorCode
from amber.core.coordinator import (
    CHAT_SPECIALISTS,
    PLAN_TEMPLATES,
    ControlCommand,
    ControlResult,
    Coordinator,
    UploadRejected,
    stream_chat,
)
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
MAX_UPLOAD_BYTES = 25 * 1024 * 1024
_INLINE_TYPES = frozenset({"application/pdf", "image/png", "image/jpeg"})
_NOSNIFF = {"X-Content-Type-Options": "nosniff"}
_DOWNLOAD_TYPES = frozenset({"application/xml", "text/xml"})  # schedule files: never inline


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


def _says_something(value: object) -> bool:
    """False for nothing at all: null, blank text, or a list or object holding only those."""
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, Mapping):
        return any(_says_something(v) for v in cast(Mapping[object, object], value).values())
    if isinstance(value, list):
        return any(_says_something(v) for v in cast(list[object], value))
    return value is not None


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

    # --- additive streaming chat, uploads, artifacts, and open-item answers -------------------
    # Kept out of OpenAPI (`include_in_schema=False`) so `fixtures/servers/openapi.json` stays
    # invariant while enabling full interactive console flows.

    async def _answer_open_item_mw(
        http: HttpRequest, call_next: RequestResponseEndpoint
    ) -> Response:
        if http.method != "POST" or http.url.path != "/v1/controls":
            return await call_next(http)
        raw = await http.body()
        try:
            body: dict[str, Any] = json.loads(raw or b"{}")
        except ValueError:
            body = {}
        if body.get("command") != "answer_open_item":

            async def receive() -> dict[str, Any]:
                return {"type": "http.request", "body": raw, "more_body": False}

            return await call_next(HttpRequest(http.scope, receive))
        try:
            who = principal(
                authorization=http.headers.get("authorization"),
                x_api_key=http.headers.get("x-api-key"),
            )
            who.require(ROLE_OPERATOR)
            if who.human is None:
                raise AuthError("only a person answers an open item", status=403)
        except (AuthError, ApiError) as exc:
            err = from_exception(exc)
            return JSONResponse(err.body(), status_code=err.status)
        args = dict(body.get("args") or {})
        if not _says_something(args.get("answer")):
            return JSONResponse(
                {"code": "SCHEMA_INVALID", "message": "Write an answer first: it was empty."},
                status_code=422,
            )
        out = await coordinator.answer_open_item(
            command_id=str(body.get("command_id") or ""),
            run_id=str(body.get("run_id") or ""),
            open_item_id=str(args.get("open_item_id") or ""),
            answer=dict(args.get("answer") or {}),
            actor=who.actor,
            access=access_for(who),
        )
        return JSONResponse(out)

    app.add_middleware(BaseHTTPMiddleware, dispatch=_answer_open_item_mw)

    @app.post("/v1/chat", include_in_schema=False)
    async def chat_stream(
        http: HttpRequest, who: Annotated[Principal, Depends(principal)]
    ) -> StreamingResponse:
        who.require(ROLE_CALLER)
        body: dict[str, Any] = await http.json()
        prompt = str(body.get("prompt") or "").strip()
        if not prompt:
            raise ApiError(
                400, str(ErrorCode.SCHEMA_INVALID), "prompt is required", field="/prompt"
            )
        raw_docs: list[Any] = list(body.get("document_ids") or [])
        doc_ids: list[str] = [str(d) for d in raw_docs if d]
        raw_hist: list[Any] = list(body.get("history") or [])
        history: list[dict[str, Any]] = [
            cast(dict[str, Any], m) for m in raw_hist if isinstance(m, dict)
        ]
        raw_size = str(body.get("size") or "medium").strip().lower()
        chat_size = raw_size if raw_size in ("small", "medium", "large") else "medium"
        reviewed = [str(d) for d in list(body.get("reviewed_document_ids") or []) if d]
        chosen = str(body.get("specialist") or "") or None
        if chosen is not None and chosen not in CHAT_SPECIALISTS:
            raise ApiError(
                400, str(ErrorCode.SCHEMA_INVALID), "unknown specialist", field="/specialist"
            )
        return StreamingResponse(
            stream_chat(
                coordinator,
                access=access_for(who),
                prompt=prompt,
                document_ids=doc_ids,
                history=history,
                reviewed_document_ids=reviewed,
                actor=who.caller,
                mode=str(body.get("mode") or "agentic"),
                size=chat_size,
                specialist=chosen,
            ),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/v1/chat/handoffs/{handoff_id}/continue", include_in_schema=False)
    async def continue_chat_handoff(
        handoff_id: str, who: Annotated[Principal, Depends(principal)]
    ) -> Envelope:
        who.require(ROLE_CALLER)
        who.require(ROLE_OPERATOR)
        try:
            return await coordinator.continue_handoff(
                handoff_id, actor=who.caller, access=access_for(who)
            )
        except ResultAccessDenied as exc:
            raise ApiError(403, str(ErrorCode.POLICY_BLOCKED), str(exc)) from exc
        except KeyError as exc:
            raise ApiError(404, "NOT_FOUND", "No resumable handoff was found.") from exc
        except ValueError as exc:
            raise ApiError(409, "HANDOFF_NOT_RELEASED", str(exc)) from exc

    @app.post("/v1/runs/start", include_in_schema=False)
    async def start_run_route(
        http: HttpRequest, who: Annotated[Principal, Depends(principal)]
    ) -> JSONResponse:
        who.require(ROLE_CALLER)
        body: dict[str, Any] = await http.json()
        target_path = str(body.get("path") or "").lstrip("/")
        payload = dict(body.get("body") or body)
        specialist: str | None = None
        tool_name = "suite.assess_package"
        if target_path.startswith("suite/"):
            tool_name = f"suite.{target_path.split('/', 1)[1]}"
        elif "/" in target_path:
            parts = target_path.split("/")
            specialist, short = parts[0], parts[1]
            ref = coordinator.resolve(specialist, short)
            tool_name = ref.tool
        req = Request.model_validate(bind_caller(payload, who))
        run_id, _task = await coordinator.start_run(
            req, access=access_for(who), tool=tool_name, specialist=specialist
        )
        return JSONResponse({"run_id": run_id, "request_id": req.request_id}, status_code=202)

    @app.get("/v1/runs", include_in_schema=False)
    async def list_runs_route(who: Annotated[Principal, Depends(principal)]) -> dict[str, Any]:
        who.require(ROLE_VIEWER)
        return {
            "runs": [
                {
                    "run_id": rid,
                    "result_ids": coordinator.result_ids(rid),
                    **coordinator.run_meta(rid),
                }
                for rid in coordinator.list_runs()
            ]
        }

    @app.get("/v1/documents", include_in_schema=False)
    async def list_documents_route(who: Annotated[Principal, Depends(principal)]) -> dict[str, Any]:
        who.require(ROLE_VIEWER)
        return {"documents": coordinator.list_documents()}

    @app.post("/v1/documents", include_in_schema=False)
    async def upload_document_route(
        http: HttpRequest, who: Annotated[Principal, Depends(principal)]
    ) -> JSONResponse:
        who.require(ROLE_CALLER)
        ctype = http.headers.get("content-type", "")
        too_big = ApiError(
            413,
            str(ErrorCode.SCHEMA_INVALID),
            f"upload exceeds {MAX_UPLOAD_BYTES // (1024 * 1024)} MB",
        )
        length = http.headers.get("content-length", "")
        # base64 in JSON is 4/3 of the file; refuse anything clearly larger before reading it
        if length.isdigit() and int(length) > MAX_UPLOAD_BYTES * 3 // 2:
            raise too_big
        if "multipart/form-data" in ctype:
            form = await http.form()
            file_field = form.get("file")
            if file_field is None or isinstance(file_field, str):
                raise ApiError(400, str(ErrorCode.SCHEMA_INVALID), "missing multipart file")
            raw = await file_field.read()
            filename = getattr(file_field, "filename", None)
            doc_type = str(form.get("doc_type") or "auto")
            project_id = str(form.get("project_id") or "PRJ-DEMO")
        else:
            body: dict[str, Any] = await http.json()
            raw = base64.b64decode(str(body.get("content_base64") or ""))
            filename = body.get("filename")
            doc_type = str(body.get("doc_type") or "auto")
            project_id = str(body.get("project_id") or "PRJ-DEMO")
        if not raw:
            raise ApiError(400, str(ErrorCode.SCHEMA_INVALID), "empty file upload")
        if len(raw) > MAX_UPLOAD_BYTES:
            raise too_big
        try:
            rec = await coordinator.upload_document(
                data=raw, doc_type=doc_type, filename=filename, project_id=project_id
            )
        except UploadRejected as exc:
            raise ApiError(400, str(ErrorCode.SCHEMA_INVALID), str(exc), field="/file") from exc
        return JSONResponse(rec, status_code=201)

    def require_price_view_for_quotes(document_id: str, who: Principal) -> None:
        if who.price_view:
            return
        for doc in coordinator.list_documents():
            if doc["document_id"] == document_id and doc["doc_type"] in ("quote", "bid"):
                raise ApiError(
                    403, str(ErrorCode.POLICY_BLOCKED), f"{document_id} withheld: no price access"
                )

    @app.get("/v1/documents/{document_id}/original", include_in_schema=False)
    async def document_original_route(
        document_id: str, who: Annotated[Principal, Depends(principal)]
    ) -> Response:
        who.require(ROLE_VIEWER)
        require_price_view_for_quotes(document_id, who)
        found = coordinator.document_original(document_id)
        if found is None:
            raise ApiError(404, "NOT_FOUND", document_id)
        raw, media_type = found
        if media_type in _INLINE_TYPES:
            return Response(raw, media_type=media_type, headers=_NOSNIFF)
        return Response(
            raw,
            media_type=media_type if media_type in _DOWNLOAD_TYPES else "application/octet-stream",
            headers={**_NOSNIFF, "Content-Disposition": "attachment"},
        )

    @app.get("/v1/documents/{document_id}/pages/{page_no}.png", include_in_schema=False)
    async def document_page_png_route(
        document_id: str,
        page_no: int,
        who: Annotated[Principal, Depends(principal)],
        bbox: Annotated[str | None, Query()] = None,
    ) -> Response:
        who.require(ROLE_VIEWER)
        require_price_view_for_quotes(document_id, who)
        parsed_bbox: tuple[float, float, float, float] | None = None
        if bbox:
            parts = [float(p) for p in bbox.split(",")]
            if len(parts) == 4:
                parsed_bbox = (parts[0], parts[1], parts[2], parts[3])
        png = coordinator.document_page_png(document_id, page_no, bbox=parsed_bbox)
        if png is None:
            raise ApiError(404, "NOT_FOUND", f"{document_id} page {page_no}")
        return Response(png, media_type="image/png", headers=_NOSNIFF)

    @app.get("/v1/artifacts/{artifact_id}", include_in_schema=False)
    async def artifact_route(
        artifact_id: str,
        who: Annotated[Principal, Depends(principal)],
        project_id: Annotated[str | None, Query()] = None,
        run_id: Annotated[str | None, Query()] = None,
    ) -> Response:
        who.require(ROLE_VIEWER)
        meta = coordinator.artifact_meta(artifact_id)
        if meta is not None:
            if meta.get("price_sensitive") and not who.price_view:
                raise ApiError(
                    403, str(ErrorCode.POLICY_BLOCKED), f"{artifact_id} withheld: no price access"
                )
            for did in meta.get("document_ids") or ():
                require_price_view_for_quotes(str(did), who)
            proj_ids = meta.get("project_ids") or ()
            if project_id and proj_ids and project_id not in proj_ids:
                raise ApiError(
                    403,
                    str(ErrorCode.POLICY_BLOCKED),
                    f"{artifact_id} withheld: wrong project scope",
                )
            run_ids = meta.get("run_ids") or ()
            if run_id and run_ids and run_id not in run_ids:
                raise ApiError(
                    403, str(ErrorCode.POLICY_BLOCKED), f"{artifact_id} withheld: wrong run scope"
                )
        found = coordinator.read_artifact(artifact_id)
        if found is None:
            raise ApiError(404, "NOT_FOUND", artifact_id)
        raw, media_type = found
        return Response(raw, media_type=media_type, headers=_NOSNIFF)

    return app
