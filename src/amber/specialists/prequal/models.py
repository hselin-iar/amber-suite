"""Internal, typed inputs for pre-qualification calculations."""

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from amber.core.contract import StrictModel
from amber.core.contract.tasks.prequal import (
    CriterionSource,
    CriterionTemplate,
    DocClass,
    FinStatementType,
    Operator,
    Sha256,
    TradeScope,
    UsState,
    ValueUnit,
)


class FinancialStatement(StrictModel):
    document_id: str
    statement_type: FinStatementType
    statement_date: date
    current_assets: Decimal | None
    current_liabilities: Decimal | None
    total_liabilities: Decimal | None
    equity: Decimal | None
    evidence_ids: tuple[str, ...]


class Criterion(StrictModel):
    criterion_id: str
    criteria_set_id: str
    template: CriterionTemplate
    pqc_id: str
    parameter: str
    operator: Operator
    threshold: Decimal | str | int | bool | None
    unit: ValueUnit
    hard: bool
    required: bool
    info_only: bool = False
    window_days: int | None = None
    source: CriterionSource
    basis: str
    source_evidence_id: str | None = None
    alternatives: tuple[DocClass, ...] = ()
    policy_line: Literal["gl", "auto", "umbrella", "excess", "wc_el"] | None = None


class CriteriaSet(StrictModel):
    criteria_set_id: str
    package_id: str
    version: int
    policy_profile_id: str
    policy_profile_hash: Sha256
    jurisdiction_profile_id: str
    work_states: tuple[UsState, ...]
    package_value_usd: Decimal | None
    naics_code: str | None
    trade_scope: TradeScope
    criteria: tuple[Criterion, ...]
    source_document_hashes: dict[str, Sha256]
    restricted_templates: dict[str, tuple[CriterionTemplate, ...]]
    frozen_at: datetime | None
    hash: Sha256 | None
    created_by_result_id: str
    first_vendor_read_at: datetime | None = None
