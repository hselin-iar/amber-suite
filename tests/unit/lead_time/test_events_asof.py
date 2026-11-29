import itertools
from datetime import date

import pytest

from amber.core.contract import EVENT_ORDER
from amber.specialists.lead_time.domain.asof import AsOfMissing, AsOfRange, parse_as_of
from amber.specialists.lead_time.domain.events import SEGMENT_STAGE, event_index, segments_between


def test_event_order_chronological() -> None:
    assert event_index("PO_PLACED") < event_index("SUBMITTAL_APPROVED")
    assert list(SEGMENT_STAGE) == list(itertools.pairwise(EVENT_ORDER))


def test_segments_between() -> None:
    assert segments_between("PO_PLACED", "RELEASED_TO_PRODUCTION") == [
        ("PO_PLACED", "SUBMITTAL_APPROVED"),
        ("SUBMITTAL_APPROVED", "RELEASED_TO_PRODUCTION"),
    ]
    assert segments_between("PO_PLACED", "PO_PLACED") == []
    assert segments_between("ACCEPTED", "PO_PLACED") == []


@pytest.mark.parametrize(
    ("text", "start", "end"),
    [
        ("Q2 2025", date(2025, 4, 1), date(2025, 6, 30)),
        ("2Q25", date(2025, 4, 1), date(2025, 6, 30)),
        ("H1 2025", date(2025, 1, 1), date(2025, 6, 30)),
        ("June 2025", date(2025, 6, 1), date(2025, 6, 30)),
        ("2025", date(2025, 1, 1), date(2025, 12, 31)),
        ("mid-2025", date(2025, 1, 1), date(2025, 12, 31)),
        ("as of 2025-06-30", date(2025, 6, 30), date(2025, 6, 30)),
    ],
)
def test_parse_as_of_stated(text: str, start: date, end: date) -> None:
    assert parse_as_of(text, None) == AsOfRange(start, end, "stated")


def test_parse_as_of_fallback() -> None:
    published = date(2025, 6, 30)
    assert parse_as_of("recent", published) == AsOfRange(published, published, "publish_date")
    with pytest.raises(AsOfMissing):
        parse_as_of("recent", None)
