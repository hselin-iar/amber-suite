from amber.core.contract import MilestoneEvent
from amber.core.contract.tasks.lead_time import MilestonePair
from amber.specialists.lead_time.domain.clock import normalize_range
from amber.specialists.lead_time.models import ClockContext

CONTEXT = ClockContext(22, 30, "config:approval", None, 7, 7, 7, "config:freight", False, None)


def pair(start: MilestoneEvent, end: MilestoneEvent) -> MilestonePair:
    return MilestonePair(start_event=start, end_event=end, calendar="CALENDAR_DAYS")


def test_normalize_range_after_drawings_fca() -> None:
    result = normalize_range(
        "quote",
        420,
        420,
        "SUBMITTAL_APPROVED",
        "SHIPPED",
        pair("PO_PLACED", "DELIVERED_TO_SITE"),
        CONTEXT,
        "after approved drawings",
    )
    assert (result.low_days, result.high_days) == (449, 457)
    assert [line.stage_codes for line in result.lines] == [["APPROVAL", "SHIPPING"]]


def test_normalize_range_no_unsourced_subtraction() -> None:
    result = normalize_range(
        "quote",
        400,
        450,
        "PO_PLACED",
        "ACCEPTED",
        pair("PO_PLACED", "DELIVERED_TO_SITE"),
        CONTEXT,
        None,
    )
    assert (result.low_days, result.high_days) == (400, 450)
    assert result.lines[0].days_added == 0


def test_acceptance_unbridgeable() -> None:
    result = normalize_range(
        "quote",
        400,
        450,
        "PO_PLACED",
        "DELIVERED_TO_SITE",
        pair("PO_PLACED", "ACCEPTED"),
        CONTEXT,
        None,
    )
    assert result.bridge_impossible == "ACCEPTANCE"


def test_pre_po_unbridgeable() -> None:
    result = normalize_range(
        "quote",
        400,
        450,
        "PO_PLACED",
        "DELIVERED_TO_SITE",
        pair("RFQ_ISSUED", "DELIVERED_TO_SITE"),
        CONTEXT,
        None,
    )
    assert result.bridge_impossible is not None
