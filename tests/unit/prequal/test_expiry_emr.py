from datetime import date
from decimal import Decimal

from amber.core.contract.tasks.prequal import Milestone
from amber.specialists.prequal.domain.deadlines import open_item_deadline
from amber.specialists.prequal.domain.emr import EmrRecord, emr_average
from amber.specialists.prequal.domain.expiry import compute_valid_until, expiries_before_milestones


def test_emr_prefers_interstate_and_uses_latest_years() -> None:
    result = emr_average(
        [
            EmrRecord(date(2024, 1, 1), Decimal("0.9"), "intrastate"),
            EmrRecord(date(2024, 1, 1), Decimal("0.8"), "interstate"),
            EmrRecord(date(2025, 1, 1), Decimal("1.0"), "intrastate"),
            EmrRecord(date(2026, 1, 1), Decimal("1.2"), "intrastate"),
        ],
        3,
    )
    assert result.years_used == (2024, 2025, 2026)
    assert result.consecutive
    assert result.average == Decimal("1.0")
    assert result.max_single == Decimal("1.2")


def test_expiry_and_deadline() -> None:
    mobilization = Milestone(label="mobilisation", date=date(2027, 1, 4))
    award = Milestone(label="award_date", date=date(2027, 1, 2))
    evidence_end = date(2027, 1, 1)
    assert compute_valid_until([evidence_end], [award.date]) == evidence_end
    assert expiries_before_milestones({"criterion": evidence_end}, [mobilization, award]) == [
        ("criterion", evidence_end, award),
    ]
    assert expiries_before_milestones({"criterion": award.date}, [award]) == []
    assert open_item_deadline([mobilization, award], evidence_end, 3) == evidence_end
    assert open_item_deadline([], evidence_end, 3) is None
