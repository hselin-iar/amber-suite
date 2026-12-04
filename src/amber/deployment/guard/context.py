"""Ambient CallIntent fields for the requests made inside a `call_context` block (§P.3.2)."""

from __future__ import annotations

from collections.abc import Generator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from amber.core.contract.registries import RoleAlias
from amber.core.contract.tasks.deployment import CallChannel, CallerId, CallKind


@dataclass(frozen=True, slots=True)
class CallContext:
    run_id: str
    request_id: str
    correlation_id: str
    project_id: str
    scope_id: str
    caller: CallerId
    channel: CallChannel
    call_kind: CallKind
    purpose: str
    field_paths: tuple[str, ...]
    doc_types: tuple[str, ...] = ()
    model_id: str | None = None
    role_alias: RoleAlias | None = None
    prompt_tokens_est: int | None = None
    max_output_tokens: int | None = None
    span_id: str | None = None
    node_id: str | None = None


_CURRENT: ContextVar[CallContext | None] = ContextVar("amber_egress_call_context", default=None)


@contextmanager
def call_context(
    *,
    run_id: str,
    request_id: str,
    correlation_id: str,
    project_id: str,
    scope_id: str,
    caller: CallerId,
    channel: CallChannel,
    call_kind: CallKind,
    purpose: str,
    field_paths: Sequence[str],
    doc_types: Sequence[str] = (),
    model_id: str | None = None,
    role_alias: RoleAlias | None = None,
    prompt_tokens_est: int | None = None,
    max_output_tokens: int | None = None,
    span_id: str | None = None,
    node_id: str | None = None,
) -> Generator[CallContext]:
    """Every request made inside the block (same task, or a task or `to_thread` call started
    from it) carries these fields; a nested block replaces them until it exits."""
    context = CallContext(
        run_id=run_id,
        request_id=request_id,
        correlation_id=correlation_id,
        project_id=project_id,
        scope_id=scope_id,
        caller=caller,
        channel=channel,
        call_kind=call_kind,
        purpose=purpose,
        field_paths=tuple(field_paths),
        doc_types=tuple(doc_types),
        model_id=model_id,
        role_alias=role_alias,
        prompt_tokens_est=prompt_tokens_est,
        max_output_tokens=max_output_tokens,
        span_id=span_id,
        node_id=node_id,
    )
    token = _CURRENT.set(context)
    try:
        yield context
    finally:
        _CURRENT.reset(token)


def current_context() -> CallContext | None:
    """The innermost active `call_context`, or None (NO_CALL_CONTEXT)."""
    return _CURRENT.get()
