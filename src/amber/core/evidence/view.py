"""The read surface the verifier and `cite()` need (so tests can use in-memory pages)."""

from __future__ import annotations

from typing import Protocol

from amber.core.contract.evidence import Locator
from amber.core.evidence.locator import Resolved
from amber.core.ingest.models import DocumentRecord, PageData, TableData

__all__ = ["DocumentView"]


class DocumentView(Protocol):
    def document(self, document_id: str) -> DocumentRecord:
        """The record, scope-checked; raises on unknown or out-of-scope documents."""
        ...

    def page(self, document_id: str, page_no: int) -> PageData: ...

    def tables(self, document_id: str) -> tuple[TableData, ...]: ...

    def resolve(self, document_id: str, locator: Locator) -> Resolved:
        """Canonical text under the locator; raises LocatorError when it does not resolve."""
        ...
