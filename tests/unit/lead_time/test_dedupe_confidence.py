from datetime import date

from amber.core.contract.tasks.lead_time import RubricInputs
from amber.specialists.lead_time.domain.confidence import ConfidenceCfg, evidence_band
from amber.specialists.lead_time.domain.dedupe import collapse_reposts
from tests.unit.lead_time.test_window_needby import row


def test_collapse_reposts_caps_rank() -> None:
    first = row("old", "2025-01-01", "R1").model_copy(
        update={"original_source_key": "same", "publish_date": date(2025, 1, 1)}
    )
    second = row("new", "2026-01-01", "R2").model_copy(update={"original_source_key": "same"})
    result = collapse_reposts([second, first], frozenset())
    (representative,) = result.kept
    assert representative.row_id == first.row_id
    assert representative.rank == "R3"
    assert representative.publish_date == date(2025, 1, 1)
    assert result.dropped == (("new", "duplicate_of_original"),)


def test_evidence_band_caps_and_staleness() -> None:
    inputs = RubricInputs(
        quote_complete=True,
        independent_sources=2,
        agreeing_in_window_rows=2,
        newest_evidence_age_days=30,
        clock_stated=True,
        r4_only=False,
        expert_only=False,
        extended_window_used=False,
        point_value_only=False,
    )
    cfg = ConfidenceCfg(newest_days=270, high_min_agreeing_rows=2)
    assert evidence_band(inputs, cfg) == "high"
    assert evidence_band(inputs.model_copy(update={"caps_applied": ["LT-03"]}), cfg) == "medium"
    assert evidence_band(inputs.model_copy(update={"newest_evidence_age_days": 271}), cfg) == "low"
