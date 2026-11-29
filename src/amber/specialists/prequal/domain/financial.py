"""Calculate comparable ratios without assuming missing balances are zero."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from amber.specialists.prequal.models import FinancialStatement


@dataclass(frozen=True)
class FinancialRatios:
    current_ratio: Decimal | None
    working_capital: Decimal | None
    debt_to_equity: Decimal | None
    missing: list[str]


def compute_financial_ratios(fs: FinancialStatement) -> FinancialRatios:
    missing: list[str] = []
    current = working = debt = None
    if fs.current_assets is not None and fs.current_liabilities is not None:
        working = fs.current_assets - fs.current_liabilities
        if fs.current_liabilities > 0:
            current = fs.current_assets / fs.current_liabilities
        else:
            missing.append("current_liabilities_non_positive")
    else:
        missing.extend(
            key
            for key, value in (
                ("current_assets", fs.current_assets),
                ("current_liabilities", fs.current_liabilities),
            )
            if value is None
        )
    if fs.equity is None:
        missing.append("equity")
    elif fs.equity <= 0:
        missing.append("equity_non_positive")
    elif fs.total_liabilities is not None:
        debt = fs.total_liabilities / fs.equity
    else:
        missing.append("total_liabilities")
    return FinancialRatios(current, working, debt, missing)


def statement_age_months(statement_date: date, as_of: date) -> int:
    months = (as_of.year - statement_date.year) * 12 + as_of.month - statement_date.month
    return months - int(as_of.day < statement_date.day)
