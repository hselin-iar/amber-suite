"""Evidence-layer exceptions, each carrying its registry code (`core/errors.py` maps them once)."""

from __future__ import annotations

from amber.core.contract.registries import ErrorCode, OpenItemReason

__all__ = ["CiteError", "EvidenceError", "OriginalCorrupted", "ScopeViolation"]


class EvidenceError(Exception):
    code: ErrorCode | OpenItemReason = ErrorCode.INSUFFICIENT_EVIDENCE

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class ScopeViolation(EvidenceError):
    """A document outside the run's scopes (DOC3-overall §3.5: blocked)."""

    code = ErrorCode.SCOPE_VIOLATION


class OriginalCorrupted(EvidenceError):
    """Stored bytes no longer hash to `document_version_hash`."""

    code = OpenItemReason.DOCUMENT_STALE


class CiteError(EvidenceError):
    """cite() could not build a quote from the document (located, repairable message)."""

    code = ErrorCode.INSUFFICIENT_EVIDENCE
