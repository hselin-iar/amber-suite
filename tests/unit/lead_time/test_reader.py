from typing import Any

import pytest

from amber.core.contract import Confidence, Finding, Value
from amber.core.contract.ids import finding_id, subject_key
from amber.specialists.lead_time.reader import LeadTimeFindingReader


@pytest.mark.parametrize(
    ("kind", "field", "value"),
    [
        ("delivery_claim", "delivery_weeks_low", 12),
        ("delivery_claim_flag", "product_id", "SYN-PRODUCT"),
        ("submittal_summary", "open_blocking", 2),
        ("delivery_risk_class", "item_id", "SYN-ITEM"),
    ],
)
def test_reader_copies_only_allowlisted_fields(kind: str, field: str, value: Any) -> None:
    subject = {"item_id": "SYN-ITEM"}
    finding = Finding(
        finding_id=finding_id(kind, subject, []),
        subject_key=subject_key("synthetic", subject),
        type=kind,
        statement="Synthetic text that stays out of the projection",
        severity="info",
        values=[
            Value(field=field, value=value, status="ok"),
            Value(field="price", value="synthetic restricted data", status="ok"),
        ],
        confidence=Confidence(
            band="high", kind="extraction", calibration="uncalibrated", method="synthetic"
        ),
        evidence_ids=[],
        payload={field: value, "price": "synthetic restricted data"},
    )

    class Findings:
        def get(self, finding_id: str) -> Finding:
            assert finding_id == finding.finding_id
            return finding

    result = LeadTimeFindingReader(Findings()).get(finding.finding_id)
    assert result.fields == {field: value}
    assert "synthetic restricted data" not in result.model_dump_json()
