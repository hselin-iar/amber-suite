"""Error envelope mapping (DOC2-overall §2.7; DOC3-overall §3.10).

HTTP errors that happen before the coordinator runs are `{code, message, field, retryable}`. A run
that reached the coordinator always answers with its Envelope (HTTP 200), whatever its status:
`blocked`, `needs_human` and `abstained` are results, not failures. On MCP only an `error`
status sets `isError`.
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from amber.core.contract.envelope import Envelope
from amber.core.contract.registries import ErrorCode
from amber.core.coordinator import UnknownTarget
from amber.core.coordinator.api import ResultAccessDenied
from amber.servers.auth import AuthError

__all__ = ["ApiError", "from_exception", "is_error"]


class ApiError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        field: str | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.field = field
        self.retryable = retryable

    def body(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "field": self.field,
            "retryable": self.retryable,
        }


def from_exception(exc: BaseException) -> ApiError:
    if isinstance(exc, ApiError):
        return exc
    if isinstance(exc, AuthError):
        code = "UNAUTHENTICATED" if exc.status == 401 else str(ErrorCode.POLICY_BLOCKED)
        return ApiError(exc.status, code, str(exc))
    if isinstance(exc, ResultAccessDenied):
        return ApiError(403, str(ErrorCode.POLICY_BLOCKED), str(exc))
    if isinstance(exc, UnknownTarget):
        return ApiError(404, "NOT_FOUND", str(exc))
    if isinstance(exc, ValidationError):
        first = exc.errors()[0] if exc.errors() else {"loc": (), "msg": str(exc)}
        field = "/" + "/".join(str(p) for p in first["loc"]) if first["loc"] else None
        return ApiError(400, str(ErrorCode.SCHEMA_INVALID), str(first["msg"]), field=field)
    return ApiError(500, "other", f"{type(exc).__name__}: {exc}"[:300], retryable=True)


def is_error(env: Envelope) -> bool:
    """MCP `isError`: only an `error` status (never blocked / needs_human / abstained)."""
    return env.status == "error"
