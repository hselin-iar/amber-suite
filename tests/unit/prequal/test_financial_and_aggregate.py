from datetime import date
from decimal import Decimal

from hypothesis import given
from hypothesis import strategies as st

from amber.core.contract.tasks.prequal import CriterionStatus, FinStatementType, ScreenResult
from amber.specialists.prequal.domain.bands import BandCfg, band_for
from amber.specialists.prequal.domain.financial import (
    compute_financial_ratios,
    statement_age_months,
)
from amber.specialists.prequal.domain.naics import naics_fallback_chain
from amber.specialists.prequal.models import FinancialStatement
from amber.specialists.prequal.rules.aggregate import CriterionAssessment, screen_result


def test_financial() -> None:
    financials = FinancialStatement(
        document_id="DOC-SYN-FIN",
        statement_type=FinStatementType.reviewed,
        statement_date=date(2026, 1, 31),
        current_assets=Decimal(50),
        current_liabilities=Decimal(25),
        total_liabilities=Decimal(40),
        equity=Decimal(0),
        evidence_ids=(),
    )
    ratios = compute_financial_ratios(financials)
    assert ratios.current_ratio == 2
    assert ratios.working_capital == 25
    assert ratios.debt_to_equity is None
    assert ratios.missing == ["equity_non_positive"]
    assert statement_age_months(financials.statement_date, date(2026, 2, 28)) == 0


def test_bands_and_naics() -> None:
    assert (
        band_for(Decimal("1.08"), Decimal(1), "<=", BandCfg("absolute", Decimal(".10")))
        == "borderline"
    )
    assert band_for(Decimal("1.11"), Decimal(1), "<=", BandCfg("relative", Decimal(".10"))) == "out"
    assert naics_fallback_chain("238210") == ["238210", "23821", "2382", "238", "23"]


@given(st.sampled_from(list(CriterionStatus)), st.booleans(), st.booleans())
def test_aggregate_requires_hard_not_met_to_fail(
    status: CriterionStatus,
    hard: bool,
    restricted: bool,
) -> None:
    criterion = CriterionAssessment(status, hard=hard, required=True)
    result = screen_result([criterion], restricted=restricted)
    if result == ScreenResult.criterion_failed:
        assert hard
        assert status == CriterionStatus.not_met
        assert not restricted
    if status == CriterionStatus.unknown:
        assert result == ScreenResult.insufficient_evidence
