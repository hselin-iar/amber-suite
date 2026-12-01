"""Typed OpenItem constructors for bid_leveling reason codes (DOC3 §P.6)."""

from __future__ import annotations

from typing import Any

__all__ = ["make_open_item"]


def make_open_item(
    *,
    reason_code: str,
    blocking: bool,
    owner_role: str,
    question: str,
    bidder_id: str | None = None,
    finding_id: str | None = None,
    decision_kind: str = "open_item_answer",
) -> dict[str, Any]:
    """Construct canonical open-item dictionary matching DOC3 §P.6."""
    return {
        "reason_code": reason_code,
        "blocking": blocking,
        "owner_role": owner_role,
        "bidder_id": bidder_id,
        "finding_id": finding_id,
        "decision_kind": decision_kind,
        "question": question,
    }
