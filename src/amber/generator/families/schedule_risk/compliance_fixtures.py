"""Synthetic upstream `compliance` and submittal-register fixtures (DOC3 §P.10)."""

from __future__ import annotations

from typing import Any

__all__ = ["make_compliance_fixture", "make_register_pdf_text"]


def make_compliance_fixture(
    *,
    result_id: str,
    item_id: str,
    submittal_id: str,
    open_blocking: int = 0,
    open_review: int = 0,
    long_lead: bool = True,
) -> dict[str, Any]:
    """Build an in-memory `submittal_summary` payload matching `parse_compliance_view`."""
    return {
        "finding_id": result_id,
        "type": "submittal_summary",
        "severity": "review" if (open_blocking or open_review) else "info",
        "payload": {
            "result_id": result_id,
            "item_id": item_id,
            "submittal_id": submittal_id,
            "submittal_revision": "0",
            "open_blocking": open_blocking,
            "open_review": open_review,
            "long_lead": long_lead,
        },
    }


def make_register_pdf_text(*, submittal_id: str, po_date: str, promised_date: str) -> str:
    """Format a single-line submittal procurement register record."""
    return f"Submittal {submittal_id} | PO Date: {po_date} | Promised Delivery: {promised_date}"
