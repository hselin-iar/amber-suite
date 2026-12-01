"""Gateway exceptions, each with its §2.5 error code; `core/errors.py` maps them to `errors[]`."""

from __future__ import annotations

from amber.core.contract.registries import ErrorCode, RoleAlias

__all__ = ["EgressDenied", "LlmError", "ModelUnavailable", "SchemaInvalid"]


class LlmError(Exception):
    """A model call that could not produce a result. Never rerouted to another model."""

    code: ErrorCode = ErrorCode.MODEL_UNAVAILABLE

    def __init__(
        self, message: str, *, role: RoleAlias | str | None = None, retryable: bool = False
    ) -> None:
        super().__init__(message)
        self.message = message
        self.role = RoleAlias(role) if role is not None else None
        self.retryable = retryable


class ModelUnavailable(LlmError):
    """The alias has no usable model: not configured, a placeholder, down, or refusing calls."""

    code = ErrorCode.MODEL_UNAVAILABLE


class SchemaInvalid(LlmError):
    """The response schema is not allowed, or the output failed validation after the repair."""

    code = ErrorCode.SCHEMA_INVALID


class EgressDenied(LlmError):
    """`egress.check()` refused the request; no retry (DOC3-private_deployment INV-3)."""

    code = ErrorCode.EGRESS_DENIED
