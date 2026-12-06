"""Gateway exceptions, each with its §2.5 error code; `core/errors.py` maps them to `errors[]`."""

from __future__ import annotations

from amber.core.contract.registries import ErrorCode, RoleAlias

__all__ = ["EgressDenied", "LlmError", "ModelUnavailable", "QuotaExceeded", "SchemaInvalid"]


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


class QuotaExceeded(ModelUnavailable):
    """The provider refused the call for rate or quota reasons (HTTP 429).

    Same code and handling as `ModelUnavailable` everywhere in the specialists; the subclass lets
    an eval harness tell "the provider paused us" from "the model failed" and stop before the
    outage is scored as a result (`quota.watch_quota`). `retry_after_s` is the provider's own hint.
    """

    def __init__(
        self,
        message: str,
        *,
        role: RoleAlias | str | None = None,
        retry_after_s: float | None = None,
    ) -> None:
        super().__init__(message, role=role, retryable=True)
        self.retry_after_s = retry_after_s


class SchemaInvalid(LlmError):
    """The response schema is not allowed, or the output failed validation after the repair."""

    code = ErrorCode.SCHEMA_INVALID


class EgressDenied(LlmError):
    """`egress.check()` refused the request; no retry (DOC3-private_deployment INV-3)."""

    code = ErrorCode.EGRESS_DENIED
