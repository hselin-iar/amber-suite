"""Synthetic upstream `lead_time` fixtures for schedule risk eval (DOC3 §P.10)."""

from __future__ import annotations

from datetime import date
from typing import Any

__all__ = ["make_lead_time_fixture"]


def make_lead_time_fixture(
    *,
    result_id: str,
    item_id: str,
    p10_days: int,
    p50_days: int,
    p80_days: int,
    as_of: date,
    valid_until: date,
    scenario_quote_id: str = "SQ-PRIMARY",
) -> dict[str, Any]:
    """Build an in-memory `lead_time_estimate` payload matching `parse_lead_time_views`."""
    return {
        "finding_id": result_id,
        "type": "lead_time_estimate",
        "severity": "info",
        "payload": {
            "result_id": result_id,
            "item_id": item_id,
            "scenario_quote_id": scenario_quote_id,
            "p10_days": p10_days,
            "p50_days": p50_days,
            "p80_days": p80_days,
            "as_of": as_of.isoformat(),
            "valid_until": valid_until.isoformat(),
            "milestone_pair": {"start": "PO_PLACED", "end": "DELIVERED_TO_SITE"},
        },
    }
