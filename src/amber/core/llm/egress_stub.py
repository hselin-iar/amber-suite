"""Stub egress guard: every gateway request passes `check()` until A12 wires the real guard.

Names and fields follow DOC3-private_deployment §P.2.6 and §P.3.2 (`CallIntent`, `Decision`,
`call_context`, `get_http_client`, `GuardedTransport`) so A12 row 7 swaps the implementation, not
the callers. The stub allows everything unless a test passes `deny`, and records each intent.
Like the real transport it refuses a request made outside a `call_context` (`NO_CALL_CONTEXT`).
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

import httpx

__all__ = [
    "CallContextFn",
    "EgressBlocked",
    "GetHttpClient",
    "GuardedTransport",
    "StubCallIntent",
    "StubDecision",
    "StubEgressGuard",
    "call_context",
    "egress_refusal",
    "stub_http_client_factory",
]


@dataclass(frozen=True)
class StubCallIntent:
    """The fields of `CallIntent` (§P.2.6) that core/llm supplies or the transport computes."""

    run_id: str
    request_id: str
    correlation_id: str
    project_id: str
    scope_id: str
    caller: str
    channel: str
    call_kind: str
    destination: str
    """host:port of the real request."""
    path: str | None
    purpose: str
    field_paths: tuple[str, ...]
    payload_hash: str
    payload_bytes: int
    model_id: str | None = None
    role_alias: str | None = None
    prompt_tokens_est: int | None = None
    max_output_tokens: int | None = None


@dataclass(frozen=True)
class StubDecision:
    decision: Literal["allow", "block"]
    rule_id: str
    reason_code: str

    @property
    def allowed(self) -> bool:
        return self.decision == "allow"


class EgressBlocked(PermissionError):
    """Raised by the transport on a non-allow decision (mapped by core/llm to EGRESS_DENIED)."""

    def __init__(self, decision: StubDecision) -> None:
        super().__init__(f"egress blocked: {decision.rule_id} {decision.reason_code}")
        self.decision = decision
        self.reason_code = decision.reason_code


def egress_refusal(exc: BaseException) -> PermissionError | None:
    """The egress refusal in `exc` or its `__cause__` chain: a `PermissionError` carrying a
    `.decision` (this stub's `EgressBlocked`, `amber.deployment.EgressBlocked`) or a
    `.reason_code` (the socket hook's `EgressViolation`, which httpcore wraps in ConnectError).
    Core may not import deployment internals, so the refusal is recognised by shape and mapped
    to EGRESS_DENIED. `__context__` is not followed (an error raised while handling a refusal
    is not caused by it), except out of an httpcore/httpx exception: httpcore re-raises a socket
    error as its own ConnectError with the cause suppressed, so it sits in `__context__`."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        if isinstance(current, PermissionError) and (
            hasattr(current, "decision") or hasattr(current, "reason_code")
        ):
            return current
        seen.add(id(current))
        nxt = current.__cause__
        if nxt is None and _wraps_bare(current):
            nxt = current.__context__
        current = nxt
    return None


def _wraps_bare(exc: BaseException) -> bool:
    return type(exc).__module__.partition(".")[0] in _BARE_WRAPPERS


_BARE_WRAPPERS = frozenset({"httpcore", "httpx"})


_CONTEXT: ContextVar[dict[str, Any] | None] = ContextVar("amber_llm_call_context", default=None)


@contextmanager
def call_context(
    *,
    run_id: str,
    request_id: str,
    correlation_id: str,
    project_id: str,
    scope_id: str,
    caller: str,
    channel: str,
    call_kind: str,
    purpose: str,
    field_paths: Sequence[str] = (),
    model_id: str | None = None,
    role_alias: str | None = None,
    prompt_tokens_est: int | None = None,
    max_output_tokens: int | None = None,
) -> Generator[None]:
    """Ambient CallIntent fields for the requests made inside the block (§P.3.2)."""
    token = _CONTEXT.set(
        {
            "run_id": run_id,
            "request_id": request_id,
            "correlation_id": correlation_id,
            "project_id": project_id,
            "scope_id": scope_id,
            "caller": caller,
            "channel": channel,
            "call_kind": call_kind,
            "purpose": purpose,
            "field_paths": tuple(field_paths),
            "model_id": model_id,
            "role_alias": role_alias,
            "prompt_tokens_est": prompt_tokens_est,
            "max_output_tokens": max_output_tokens,
        }
    )
    try:
        yield
    finally:
        _CONTEXT.reset(token)


class CallContextFn(Protocol):
    def __call__(
        self,
        *,
        run_id: str,
        request_id: str,
        correlation_id: str,
        project_id: str,
        scope_id: str,
        caller: str,
        channel: str,
        call_kind: str,
        purpose: str,
        field_paths: Sequence[str] = (),
        model_id: str | None = None,
        role_alias: str | None = None,
        prompt_tokens_est: int | None = None,
        max_output_tokens: int | None = None,
    ) -> Any: ...


GetHttpClient = Callable[[str, str], httpx.AsyncClient]
"""`get_http_client(caller, purpose)`: the only way core/llm obtains an HTTP client (A12 row 6)."""


@dataclass
class StubEgressGuard:
    """Allows every request (unless `deny` says otherwise) and records the intents."""

    deny: Callable[[StubCallIntent], bool] | None = None
    intents: list[StubCallIntent] = field(default_factory=list[StubCallIntent])

    async def check(self, intent: StubCallIntent) -> StubDecision:
        self.intents.append(intent)
        if self.deny is not None and self.deny(intent):
            return StubDecision("block", "PD-2", "NOT_ON_ALLOWLIST")
        return StubDecision("allow", "ALLOW", "OK_ALLOWLISTED")


class GuardedTransport(httpx.AsyncBaseTransport):
    """Builds the intent from the ambient context plus the real request, checks, then sends."""

    def __init__(
        self, guard: StubEgressGuard, inner: httpx.AsyncBaseTransport, *, owns_inner: bool = True
    ) -> None:
        self._guard = guard
        self._inner = inner
        self._owns_inner = owns_inner

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        ambient = _CONTEXT.get()
        if ambient is None:
            raise EgressBlocked(StubDecision("block", "PD-1", "NO_CALL_CONTEXT"))
        body = await request.aread()
        url = request.url
        port = url.port or (443 if url.scheme == "https" else 80)
        intent = StubCallIntent(
            destination=f"{url.host}:{port}",
            path=url.path,
            payload_hash="sha256:" + hashlib.sha256(body).hexdigest(),
            payload_bytes=len(body),
            **ambient,
        )
        decision = await self._guard.check(intent)
        if not decision.allowed:
            raise EgressBlocked(decision)
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        if self._owns_inner:
            await self._inner.aclose()


def stub_http_client_factory(
    guard: StubEgressGuard | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    *,
    timeout_s: float = 600.0,
) -> GetHttpClient:
    """A `get_http_client` whose clients route every request through `GuardedTransport`."""
    active_guard = guard or StubEgressGuard()

    def get_http_client(caller: str, purpose: str) -> httpx.AsyncClient:
        del caller, purpose  # the real factory keys its manifest lookup on these
        guarded = (
            GuardedTransport(active_guard, httpx.AsyncHTTPTransport())
            if transport is None
            else GuardedTransport(active_guard, transport, owns_inner=False)
        )
        return httpx.AsyncClient(transport=guarded, timeout=timeout_s)

    return get_http_client
