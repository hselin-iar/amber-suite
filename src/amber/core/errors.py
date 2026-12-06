"""Exception to error-code mapping, the one boundary (DOC3-overall §3.0).

`abstained` and `needs_human` are results, not exceptions. An exception that reaches the shell is
mapped here to an `ErrorItem` code, a retryable flag and an envelope status: a policy stop is
`blocked`, anything else `error` (DOC2-overall §2.5 status semantics).

Two sources, most specific first: classes registered with `register(exc, code, retryable)`
(specialists do this at import, DOC3-spec_submittal_compliance §P.6; core never imports a
specialist), then the `code` (and `retryable`) attribute that core exceptions carry (`core.llm`,
`core.store`, `core.evidence`). Anything else is a system failure.

An exception group (a failed `asyncio.TaskGroup` of units) maps by its leaves, nested groups
flattened: leaves that all map to the same (code, retryable) give that mapping; mixed leaves give
the first leaf whose code is a policy stop (`POLICY_CODES`: it decides `blocked` over `error`),
else the first leaf. The group itself is never the reason for `other`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, cast

from pydantic import ValidationError

from amber.core.agent.pipeline import AgenticRunnerUnavailable
from amber.core.contract.registries import ErrorCode
from amber.core.tools.base import ToolArgsInvalid

__all__ = [
    "POLICY_CODES",
    "ErrorMapping",
    "chosen_leaf",
    "map_exception",
    "register",
    "registered",
]

POLICY_CODES = frozenset(
    {
        ErrorCode.POLICY_BLOCKED,
        ErrorCode.EGRESS_DENIED,
        ErrorCode.INJECTION_SUSPECTED,
        ErrorCode.SUBSTITUTION_NOT_PERMITTED,
        ErrorCode.SCOPE_VIOLATION,
        ErrorCode.OPERATOR_DENIED,
    }
)
"""Codes that are a policy stop: the envelope status is `blocked`, not `error` (§2.5)."""


@dataclass(frozen=True)
class ErrorMapping:
    code: ErrorCode | Literal["other"]
    retryable: bool
    status: Literal["blocked", "error"]
    field: str | None = None


_REGISTRY: dict[type[BaseException], tuple[ErrorCode, bool]] = {}


def register(exception: type[BaseException], code: ErrorCode | str, retryable: bool) -> None:
    """Map an exception class (and its subclasses) to an error code. Re-registering a class with
    a different mapping is an error; the same mapping again is a no-op (re-import safe)."""
    mapped = (ErrorCode(code), retryable)
    existing = _REGISTRY.get(exception)
    if existing is not None and existing != mapped:
        raise ValueError(f"{exception.__name__} is already mapped to {existing}")
    _REGISTRY[exception] = mapped


def registered() -> dict[type[BaseException], tuple[ErrorCode, bool]]:
    return dict(_REGISTRY)


def _status(code: ErrorCode) -> Literal["blocked", "error"]:
    return "blocked" if code in POLICY_CODES else "error"


def _map_one(exc: BaseException) -> ErrorMapping:
    field = getattr(exc, "field", None)
    field = field if isinstance(field, str) else None
    for cls in type(exc).__mro__:
        found = _REGISTRY.get(cls)
        if found is not None:
            code, retryable = found
            return ErrorMapping(code, retryable, _status(code), field)
    carried = getattr(exc, "code", None)
    if isinstance(carried, ErrorCode):
        retryable = getattr(exc, "retryable", False)
        return ErrorMapping(carried, retryable is True, _status(carried), field)
    return ErrorMapping("other", False, "error", field)


def _leaves(exc: BaseException) -> list[BaseException]:
    if isinstance(exc, BaseExceptionGroup):
        # isinstance cannot bind the group's type parameter; every member is a BaseException
        group = cast("BaseExceptionGroup[BaseException]", exc)
        return [leaf for inner in group.exceptions for leaf in _leaves(inner)]
    return [exc]


def _choose(exc: BaseException) -> tuple[BaseException, ErrorMapping, int]:
    """(the leaf that decides the mapping, its mapping, how many other leaves there are)."""
    leaves = _leaves(exc) or [exc]
    mapped = [_map_one(leaf) for leaf in leaves]
    pick = 0
    if len({(m.code, m.retryable) for m in mapped}) > 1:
        pick = next((i for i, m in enumerate(mapped) if m.code in POLICY_CODES), 0)
    return leaves[pick], mapped[pick], len(leaves) - 1


def map_exception(exc: BaseException) -> ErrorMapping:
    return _choose(exc)[1]


def chosen_leaf(exc: BaseException) -> tuple[BaseException, int]:
    """The exception `map_exception` mapped (a group's deciding leaf, else `exc` itself) and the
    number of other leaves, for the error message."""
    leaf, _, others = _choose(exc)
    return leaf, others


register(ValidationError, ErrorCode.SCHEMA_INVALID, False)
register(ToolArgsInvalid, ErrorCode.SCHEMA_INVALID, False)
register(AgenticRunnerUnavailable, ErrorCode.MODEL_UNAVAILABLE, False)
