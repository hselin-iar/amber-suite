"""The delivery wording quoted in an open item comes only from documents that have pages."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

from amber.specialists.lead_time.pipeline import (
    _stated_delivery,  # pyright: ignore[reportPrivateUsage]
)


class _Docs:
    def document(self, document_id: str) -> SimpleNamespace:
        pages = None if document_id == "DOC-SCHEDULE" else 1
        return SimpleNamespace(scope_id="S", version=None, page_count=pages)

    def page_count(self, document_id: str) -> int:
        pages = self.document(document_id).page_count
        if pages is None:
            raise ValueError(f"document {document_id!r} has no page count")
        return int(pages)

    def page(self, document_id: str, page_no: int) -> SimpleNamespace:
        return SimpleNamespace(text="Lead time: 30 weeks after approved submittals")


def test_a_schedule_file_beside_a_quote_is_passed_over() -> None:
    ctx = cast(Any, SimpleNamespace(docs=_Docs(), scope_ids={"S"}))
    said = _stated_delivery(ctx, ["DOC-SCHEDULE", "DOC-QUOTE"])
    assert "30 weeks" in said
    assert "DOC-SCHEDULE" not in said
