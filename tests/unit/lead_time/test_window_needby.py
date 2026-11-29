from datetime import date

from amber.core.contract.tasks.lead_time import EvidenceRowRecord
from amber.specialists.lead_time.domain.needby import needby_check
from amber.specialists.lead_time.domain.window import select_window

TODAY = date(2026, 11, 29)


def row(identifier: str, as_of: str, rank: str) -> EvidenceRowRecord:
    return EvidenceRowRecord.model_validate(
        {
            "row_id": identifier,
            "source_id": "synthetic",
            "url": None,
            "publisher": "Synthetic fixture",
            "original_source_key": identifier,
            "original_source_name": "Synthetic fixture",
            "publish_date": "2026-11-01",
            "as_of_start": as_of,
            "as_of_end": as_of,
            "retrieved_at": "2026-11-01T00:00:00Z",
            "content_hash": "fixture",
            "page_quote": "Estimated lead time is 20 to 30 weeks.",
            "equipment_class": "generator_diesel",
            "size_band": "1.5-3MW",
            "construction": "standard",
            "low_weeks": "20",
            "high_weeks": "30",
            "point_value": False,
            "open_ended": False,
            "clock_start_event": "PO_PLACED",
            "clock_end_event": "DELIVERED_TO_SITE",
            "clock_phrase_quote": None,
            "rank": rank,
            "tier": "T4A_REFERENCE_ROW",
            "verified": True,
            "verifier_log": {},
        }
    )


def test_window_uses_as_of_not_publish() -> None:
    result = select_window(
        [row("old", "2023-01-01", "R1"), row("new", "2026-01-01", "R2")], TODAY, 12, 24
    )
    assert result.included == ("new",)
    assert result.excluded == (("old", "out_of_window"),)
    assert not result.extended


def test_window_extended_when_no_high_rank_rows_in_primary_window() -> None:
    result = select_window(
        [row("older", "2025-01-01", "R2"), row("new", "2026-01-01", "R4")], TODAY, 12, 24
    )
    assert result.included == ("older", "new")
    assert result.extended


def test_needby_check() -> None:
    start = date(2027, 1, 1)
    later = date(2027, 1, 10)
    assert needby_check(start, later, start) == "p80_only"
    assert needby_check(later, later, start) == "p50_and_p80"
    assert needby_check(start, later, later) == "none"
    assert needby_check(None, later, later) is None
