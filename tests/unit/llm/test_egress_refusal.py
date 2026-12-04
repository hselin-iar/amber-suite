"""core/llm recognises an egress refusal by shape (L1): a PermissionError carrying `.decision`
(the A5 stub's or `amber.deployment`'s EgressBlocked) or `.reason_code` (the socket hook's
EgressViolation), found through `__cause__` only. A refusal raised while handling some other
error (`__context__`) is not the cause of the failure."""

from __future__ import annotations

import httpx
import pytest

from amber.core import errors
from amber.core.contract.registries import ErrorCode
from amber.core.llm import EgressDenied
from amber.core.llm.egress_stub import EgressBlocked, StubDecision, egress_refusal
from amber.deployment import EgressViolation
from tests.unit.llm.fake_openai import FakeOpenAIServer
from tests.unit.llm.helpers import FakeCtx, make_gateway, standard_models

MESSAGES = [{"role": "user", "content": "synthetic"}]


def _raised(cause: BaseException, *, implicit: bool = False) -> BaseException:
    """`cause` wrapped in ConnectError (`from`), or a RuntimeError raised while handling it
    (`implicit`: context only, as our own code would)."""
    try:
        try:
            raise cause
        except BaseException as inner:
            if implicit:
                raise RuntimeError("later failure")  # noqa: B904 (context only)
            raise httpx.ConnectError("connect failed") from inner
    except (httpx.ConnectError, RuntimeError) as outer:
        return outer


def test_refusal_found_through_cause() -> None:
    blocked = EgressBlocked(StubDecision("block", "PD-2", "NOT_ON_ALLOWLIST"))
    assert egress_refusal(_raised(blocked)) is blocked
    violation = EgressViolation("192.0.2.1:443")
    assert egress_refusal(_raised(violation)) is violation


def test_refusal_in_context_only_is_ignored() -> None:
    blocked = EgressBlocked(StubDecision("block", "PD-2", "NOT_ON_ALLOWLIST"))
    assert egress_refusal(_raised(blocked, implicit=True)) is None
    assert egress_refusal(_raised(PermissionError("file mode"))) is None


@pytest.mark.asyncio
async def test_socket_violation_under_the_sdk_is_egress_denied() -> None:
    """httpcore turns the hook's EgressViolation (an OSError) into ConnectError and the SDK into
    APIConnectionError; it must still be EGRESS_DENIED, never a retryable MODEL_UNAVAILABLE."""

    def handle(request: httpx.Request) -> httpx.Response:
        try:
            raise EgressViolation("192.0.2.1:443")
        except EgressViolation as exc:
            raise httpx.ConnectError("connect failed", request=request) from exc

    gateway, _ = make_gateway(
        standard_models(), "cloud", FakeOpenAIServer(), transport=httpx.MockTransport(handle)
    )
    with pytest.raises(EgressDenied) as info:
        await gateway.chat("strong", MESSAGES, ctx=FakeCtx())
    mapped = errors.map_exception(info.value)
    assert (mapped.code, mapped.retryable) == (ErrorCode.EGRESS_DENIED, False)


@pytest.mark.asyncio
async def test_socket_violation_in_the_checker_is_egress_denied() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        try:
            raise EgressViolation("192.0.2.1:8081")
        except EgressViolation as exc:
            raise httpx.ConnectError("connect failed", request=request) from exc

    gateway, _ = make_gateway(
        standard_models(), "cloud", FakeOpenAIServer(), transport=httpx.MockTransport(handle)
    )
    with pytest.raises(EgressDenied):
        await gateway.check("claim", "evidence", ctx=FakeCtx())
