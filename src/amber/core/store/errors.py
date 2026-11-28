"""Store exceptions, each carrying its error-registry code (`core/errors.py` maps them once)."""

from __future__ import annotations

from amber.core.contract.registries import ErrorCode

__all__ = ["AppendOnlyViolation", "SchemaInvalid", "ScopeViolation", "StoreError"]


class StoreError(Exception):
    code: ErrorCode = ErrorCode.SCHEMA_INVALID

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class ScopeViolation(StoreError):
    """A read outside the run's scopes (blocked; DOC3-overall §3.5)."""

    code = ErrorCode.SCOPE_VIOLATION


class SchemaInvalid(StoreError):
    """E.g. idempotency key reuse with different input (DOC3-overall §3.5 edge cases)."""

    code = ErrorCode.SCHEMA_INVALID


class AppendOnlyViolation(StoreError):
    """An attempt to rewrite an append-only row (HumanDecision, EgressLog)."""

    code = ErrorCode.SCHEMA_INVALID
