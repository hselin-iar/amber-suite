"""Read only the fields that lead time consumes from upstream findings."""

from datetime import date
from decimal import Decimal
from typing import Protocol

from amber.core.contract import Finding, OpenModel

type FindingField = str | int | float | bool | date | Decimal | None


class _FindingLookup(Protocol):
    def get(self, finding_id: str) -> Finding: ...


_SCALAR_TYPES = (str, int, float, bool, date, Decimal, type(None))

_FIELDS = {
    "delivery_claim": frozenset(
        {
            "delivery_weeks_low",
            "delivery_weeks_high",
            "delivery_clock_phrase",
            "delivery_clock_start",
            "delivery_evidence_id",
            "valid_until_date",
            "company_id",
            "quantity",
            "item_id",
        }
    ),
    "delivery_claim_flag": frozenset(
        {
            "maker_delivery_weeks_low",
            "maker_delivery_weeks_high",
            "delivery_clock_start",
            "delivery_clock_phrase",
            "document_id",
            "product_id",
            "evidence_id",
        }
    ),
    "submittal_summary": frozenset(
        {
            "submittal_id",
            "review_due_date",
            "open_blocking",
            "open_review",
        }
    ),
}
_SCHEDULE_FINDINGS = frozenset(
    {
        "schedule_read",
        "schedule_health",
        "dcma_check",
        "procurement_check",
        "cpm_cross_check",
        "logic_cycle",
        "item_link",
        "item_unlinked",
        "procurement_chain",
        "need_by_date",
        "forecast_available",
        "slack_range",
        "finish_effect",
        "delivery_risk_class",
        "scenario_result",
        "risk_analysis",
        "date_conflict",
        "stale_input",
        "mitigation_option",
    }
)
_SCHEDULE_FIELDS = frozenset({"item_id"})


class LeadTimeFindingView(OpenModel):
    finding_id: str
    type: str
    fields: dict[str, FindingField]


class LeadTimeFindingReader:
    def __init__(self, findings: _FindingLookup) -> None:
        self._findings = findings

    def get(self, finding_id: str) -> LeadTimeFindingView:
        finding = self._findings.get(finding_id)
        allowed = _FIELDS.get(
            finding.type, _SCHEDULE_FIELDS if finding.type in _SCHEDULE_FINDINGS else frozenset()
        )
        fields: dict[str, FindingField] = {
            entry.field: entry.value
            for entry in finding.values
            if entry.field in allowed
            and entry.status == "ok"
            and isinstance(entry.value, _SCALAR_TYPES)
        }
        fields.update(
            (field, value)
            for field, value in finding.payload.items()
            if field in allowed and isinstance(value, _SCALAR_TYPES)
        )
        return LeadTimeFindingView(finding_id=finding.finding_id, type=finding.type, fields=fields)
