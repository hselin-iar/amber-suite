"""The delivery wording quoted in an open item comes only from documents that have pages."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, ClassVar, cast

import pytest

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


class _Quotes:
    _TEXT: ClassVar[dict[str, str]] = {
        "DOC-A": "Delivery: unit about ~26-28 weeks ARO",
        "DOC-B": (
            "Warranty: 24 months from shipment\n"
            "Unit Lead-time: 36 -40 weeks\n"
            "If shipment is delayed more than thirty (30) days after the shipment date"
        ),
        "DOC-C": (
            "Submittals: Estimated (6 \u2013 8 Weeks) after the order is placed.\n"
            "Equipment: Estimated (20+ Weeks) to build once drawings are agreed\n"
            "Claims for shortages in shipments are made within fifteen (15) days of receipt"
        ),
    }

    def document(self, document_id: str) -> SimpleNamespace:
        return SimpleNamespace(scope_id="S", version=f"{document_id}.pdf", page_count=1)

    def page_count(self, document_id: str) -> int:
        return 1

    def page(self, document_id: str, page_no: int) -> SimpleNamespace:
        return SimpleNamespace(text=self._TEXT[document_id])


def test_every_quote_s_delivery_wording_is_reported_and_terms_are_not() -> None:
    ctx = cast(Any, SimpleNamespace(docs=_Quotes(), scope_ids={"S"}))
    said = _stated_delivery(ctx, ["DOC-A", "DOC-B", "DOC-C"])
    for words in ("~26-28 weeks", "36 -40 weeks", "6 \u2013 8 Weeks", "20+ Weeks"):
        assert words in said
    assert "Warranty" not in said
    assert "(30) days" not in said
    assert "(15) days" not in said


@pytest.mark.parametrize(
    "line",
    ["Delivery: 120 days ARO", "Lead time: 6 months", "Ships in 10 to 12 weeks"],
)
def test_other_ways_of_writing_a_delivery_time(line: str) -> None:
    class _One(_Docs):
        def page(self, document_id: str, page_no: int) -> SimpleNamespace:
            return SimpleNamespace(text=line)

    ctx = cast(Any, SimpleNamespace(docs=_One(), scope_ids={"S"}))
    assert line in _stated_delivery(ctx, ["DOC-QUOTE"])
