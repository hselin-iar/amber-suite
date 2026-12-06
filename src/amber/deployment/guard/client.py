"""`get_http_client(caller, purpose)`: the only way to obtain an HTTP client (§P.3.2). Every
request, each redirect hop included, passes `GuardedTransport`, which builds the CallIntent from the
ambient `call_context` plus the real request and raises `EgressBlocked` on a non-allow decision.

Per request: hash and length of the real body; `host:port` of a local service becomes `local:<svc>`;
no ambient context -> a PD-1 `NO_CALL_CONTEXT` block row; a request the CallIntent refuses (a host
with `_`, an IPv6 literal, too many field paths) -> a PD-2 `NOT_ON_ALLOWLIST` block row with the
real destination (L8); `check()`; on `redact` the JSON body is redacted (`EgressGuard.redact_body`,
which also requires the real body's redaction map to equal the decision's) or the call is blocked
(PD-18); `scan_outbound` on the decoded URL path and query and the bytes about to be sent; send;
`scan_inbound` on the decoded response body. Nothing reaches the inner transport before an allow.
Clients never read proxy settings from the environment (an env proxy would mount its own transport
beside this one).
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from typing import Any
from urllib.parse import unquote_plus

import httpx
from pydantic import ValidationError

from amber.core.contract.tasks.deployment import (
    CallerId,
    CallIntent,
    CallKind,
    Decision,
    DecisionReason,
)
from amber.deployment.egress import EgressGuard, installed
from amber.deployment.egress_types import EgressBlocked, RuleHit
from amber.deployment.guard.context import CallContext, current_context
from amber.deployment.redact import RedactionRefused

__all__ = [
    "EgressBlocked",
    "GetHttpClient",
    "GuardedClient",
    "GuardedTransport",
    "get_http_client",
    "http_client_factory",
]

GetHttpClient = Callable[[CallerId, str], "GuardedClient"]

DEFAULT_TIMEOUT_S = 120.0
INVALID_DESTINATION = "invalid:0"
"""Stand-in destination of a refused CallIntent (the row keeps the real one)."""
MAX_PATH = 256
_KIND_BY_PURPOSE: dict[str, CallKind] = {
    "llm": "model",
    "checker": "model",
    "fetch": "fetch",
    "search": "search",
    "registry": "registry",
    "ocr": "ocr",
}
_MOUNTING_KWARGS = frozenset({"mounts", "proxy", "proxies", "app", "trust_env"})
"""httpx kwargs that add a transport beside the guarded one (`trust_env` would mount env
proxies)."""
HEALTH_CALLER: CallerId = "deployment"
HEALTH_PURPOSE = "health.poll"
"""The PD-13 health poll (deployment/runtime.py). A manifest purpose is `<area>.<name>`."""
HEALTH_PATH = "/health"
"""llama-server and the checker answer `GET /health` (§P.3.11); the runtime builds its health
URLs with this path, and the transport sends a `health.poll` request only as a GET to it."""
HEALTH_RUN_ID = "SYS-deployment-health"
"""The process-lifetime system run of the health poll."""
SYSTEM_RUN_PREFIX = "SYS-"
_SYSTEM_RUNS: dict[str, tuple[CallerId, str]] = {HEALTH_RUN_ID: (HEALTH_CALLER, HEALTH_PURPOSE)}
"""A system run carries only its own (caller, purpose); any other use of its id is PD-1."""
_NO_CONTEXT = RuleHit("PD-1", DecisionReason.NO_CALL_CONTEXT)
_UNDECLARED = RuleHit("PD-2", DecisionReason.NOT_IN_MANIFEST)
_REFUSED_INTENT = RuleHit("PD-2", DecisionReason.NOT_ON_ALLOWLIST)
_NOT_REDACTABLE = RuleHit("PD-18", DecisionReason.CLASS_EXCEEDS_ENTRY)


def _sha256(body: bytes) -> str:
    return "sha256:" + hashlib.sha256(body).hexdigest()


def _outbound(request: httpx.Request, body: bytes) -> bytes:
    """What `scan_outbound` sees: the decoded URL path and query (a secret can ride in either)
    and the body, one per line; headers are not scanned (they carry the provider key)."""
    path = request.url.path
    query = unquote_plus(request.url.query.decode("ascii", errors="replace"))
    return f"{path}\n{query}\n".encode() + body


def _kind_for(purpose: str) -> CallKind:
    return _KIND_BY_PURPOSE.get(purpose.partition(".")[0], "fetch")


def _binding_hit(ctx: CallContext, request: httpx.Request) -> RuleHit | None:
    """System-run and health-poll bindings the manifest cannot express: a `SYS-` run id only
    with its own caller and purpose (PD-1), and a `health.poll` request only as a GET to
    `HEALTH_PATH` (ManifestEntry has no method or path; PD-2)."""
    if ctx.run_id.startswith(SYSTEM_RUN_PREFIX) and _SYSTEM_RUNS.get(ctx.run_id) != (
        ctx.caller,
        ctx.purpose,
    ):
        return _NO_CONTEXT
    if ctx.purpose == HEALTH_PURPOSE and (
        request.method != "GET" or request.url.path != HEALTH_PATH or request.url.query
    ):
        return _UNDECLARED
    return None


class GuardedTransport(httpx.AsyncBaseTransport):
    def __init__(
        self,
        inner: httpx.AsyncBaseTransport | None = None,
        *,
        guard: EgressGuard | None = None,
    ) -> None:
        """`inner=None`: a default `httpx.AsyncHTTPTransport`. `guard=None`: the installed guard,
        looked up per request."""
        self._owns_inner = inner is None
        self._inner = inner if inner is not None else httpx.AsyncHTTPTransport()
        self._guard = guard
        self._caller: CallerId = "deployment"
        self._purpose = "deployment.unknown"

    def bind(self, caller: CallerId, purpose: str) -> None:
        """The client's caller and purpose, used only for the row of a request made outside
        any `call_context`."""
        self._caller = caller
        self._purpose = purpose

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        guard = self._guard if self._guard is not None else installed()
        body = await request.aread()
        url = request.url
        port = url.port or (443 if url.scheme == "https" else 80)
        real = f"{url.host}:{port}"
        destination = real
        service = guard.local.endpoints.get(real)
        if service is not None:
            destination = f"local:{service}"
        ctx = current_context()
        if ctx is None:
            intent = self._fallback(None, body, destination)
            raise EgressBlocked(guard.refuse(intent, _NO_CONTEXT, destination=real))
        try:
            intent = self._intent(ctx, body, destination, url.path)
        except ValidationError:
            intent = self._fallback(ctx, body, destination)
            raise EgressBlocked(guard.refuse(intent, _REFUSED_INTENT, destination=real)) from None
        bound = _binding_hit(ctx, request)
        if bound is not None:
            raise EgressBlocked(guard.refuse(intent, bound))
        decision = await guard.check(intent)
        if not decision.allowed:
            raise EgressBlocked(decision)
        send = body
        if decision.decision == "redact":
            try:
                send = guard.redact_body(body, decision)
            except (RedactionRefused, ValueError):
                raise EgressBlocked(guard.refuse(intent, _NOT_REDACTABLE)) from None
        decision = await guard.scan_outbound(intent, decision, _outbound(request, send))
        if not decision.allowed:
            raise EgressBlocked(decision)
        if send is not body:
            request = self._with_body(request, send)
        response = await self._inner.handle_async_request(request)
        return await self._screen(guard, intent, decision, request, response)

    async def aclose(self) -> None:
        if self._owns_inner:
            await self._inner.aclose()

    # --- helpers -------------------------------------------------------------------------------

    @staticmethod
    def _intent(ctx: CallContext, body: bytes, destination: str, path: str) -> CallIntent:
        return CallIntent(
            run_id=ctx.run_id,
            request_id=ctx.request_id,
            correlation_id=ctx.correlation_id,
            project_id=ctx.project_id,
            scope_id=ctx.scope_id,
            caller=ctx.caller,
            channel=ctx.channel,
            call_kind=ctx.call_kind,
            destination=destination,
            path=path[:MAX_PATH],
            purpose=ctx.purpose,
            field_paths=list(ctx.field_paths),
            doc_types=list(ctx.doc_types),
            payload_hash=_sha256(body),
            payload_bytes=len(body),
            model_id=ctx.model_id,
            role_alias=ctx.role_alias,
            prompt_tokens_est=ctx.prompt_tokens_est,
            max_output_tokens=ctx.max_output_tokens,
            span_id=ctx.span_id,
            node_id=ctx.node_id,
        )

    def _fallback(self, ctx: CallContext | None, body: bytes, destination: str) -> CallIntent:
        """A minimal valid intent for a refused request (no context, or a real request the
        CallIntent refuses): ids from the context when there is one; the destination, or
        `INVALID_DESTINATION` when it does not validate."""
        fields: dict[str, Any] = {
            "run_id": "",
            "request_id": "",
            "correlation_id": "",
            "project_id": "",
            "scope_id": "",
            "caller": self._caller,
            "channel": "guarded_client",
            "call_kind": _kind_for(self._purpose),
            "purpose": self._purpose,
        }
        if ctx is not None:
            fields.update(
                run_id=ctx.run_id,
                request_id=ctx.request_id,
                correlation_id=ctx.correlation_id,
                project_id=ctx.project_id,
                scope_id=ctx.scope_id,
                caller=ctx.caller,
                channel=ctx.channel,
                call_kind=ctx.call_kind,
                purpose=ctx.purpose,
                model_id=ctx.model_id,
            )
        fields.update(payload_hash=_sha256(body), payload_bytes=len(body))
        try:
            return CallIntent(destination=destination, **fields)
        except ValidationError:
            return CallIntent(destination=INVALID_DESTINATION, **fields)

    @staticmethod
    def _with_body(request: httpx.Request, body: bytes) -> httpx.Request:
        headers = httpx.Headers(request.headers)
        headers.pop("content-length", None)
        return httpx.Request(
            request.method,
            request.url,
            headers=headers,
            content=body,
            extensions=request.extensions,
        )

    @staticmethod
    async def _screen(
        guard: EgressGuard,
        intent: CallIntent,
        decision: Decision,
        request: httpx.Request,
        response: httpx.Response,
    ) -> httpx.Response:
        """Read the response, scan its decoded body, and hand the client a fresh response over
        the raw bytes (so its own decoding and streaming still work)."""
        stream = response.stream
        try:
            if isinstance(stream, httpx.AsyncByteStream):
                raw = b"".join([chunk async for chunk in stream])
            else:
                raw = b"".join(stream)
        finally:
            await response.aclose()
        decoded = httpx.Response(response.status_code, headers=response.headers, content=raw)
        screened = await guard.scan_inbound(intent, decision, decoded.content)
        if not screened.allowed:
            raise EgressBlocked(screened)
        return httpx.Response(
            response.status_code,
            headers=response.headers,
            stream=httpx.ByteStream(raw),
            request=request,
            extensions=response.extensions,
        )


class GuardedClient(httpx.AsyncClient):
    def __init__(
        self, *, caller: CallerId, purpose: str, transport: GuardedTransport, **kwargs: Any
    ) -> None:
        mounting = sorted(_MOUNTING_KWARGS & kwargs.keys())
        if mounting:
            raise TypeError(
                f"a GuardedClient takes no {mounting}: every request uses its transport"
            )
        kwargs.setdefault("timeout", DEFAULT_TIMEOUT_S)
        kwargs["trust_env"] = False
        transport.bind(caller, purpose)
        super().__init__(transport=transport, **kwargs)
        if self._mounts:
            raise TypeError("a GuardedClient must route every request through its transport")
        self.caller = caller
        self.purpose = purpose


def get_http_client(caller: CallerId, purpose: str) -> GuardedClient:
    return GuardedClient(caller=caller, purpose=purpose, transport=GuardedTransport())


def http_client_factory(
    *,
    inner: httpx.AsyncBaseTransport | None = None,
    guard: EgressGuard | None = None,
) -> GetHttpClient:
    """A `get_http_client` bound to an inner transport and/or guard (tests, seam wiring). A
    given `inner` is shared and stays open when a client closes."""

    def factory(caller: CallerId, purpose: str) -> GuardedClient:
        transport = GuardedTransport(inner, guard=guard)
        return GuardedClient(caller=caller, purpose=purpose, transport=transport)

    return factory
