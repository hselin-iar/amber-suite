from hypothesis import given
from hypothesis import strategies as st

from amber.core.contract.tasks.lead_time import ConversionLine
from amber.specialists.lead_time.domain.stages import build_stages, stage_sum_ok
from amber.specialists.lead_time.models import ClockContext


def test_build_stages_sum() -> None:
    context = ClockContext(22, 30, "config:approval", None, 7, 7, 7, "config:freight", False, None)
    line = ConversionLine(
        source_ref="quote",
        phrase_quote=None,
        from_start="SUBMITTAL_APPROVED",
        from_end="SHIPPED",
        to_start="PO_PLACED",
        to_end="DELIVERED_TO_SITE",
        days_added=29,
        stage_codes=["APPROVAL", "SHIPPING"],
    )
    stages, _ = build_stages(456, 519, [line], context, "witness_fat", "quote")
    assert {stage.stage: stage.p50_days for stage in stages} == {
        "APPROVAL": 22,
        "FABRICATION": 420,
        "WITNESS_FAT": 7,
        "SHIPPING": 7,
    }
    assert stage_sum_ok(stages, 456)


@given(st.integers(min_value=7, max_value=2000))
def test_stage_sum_matches_p50(days: int) -> None:
    context = ClockContext(22, 30, "config:approval", None, 7, 7, 7, "config:freight", False, None)
    stages, _ = build_stages(days, days, [], context, "witness_fat", "synthetic-quote")
    assert stage_sum_ok(stages, days)
