"""ReviewerFindingReader: allowlist and price narrowing (DOC3-RC §P.5)."""

from __future__ import annotations

from amber.core.contract.base import PriceFieldSpec, register_price_fields
from amber.core.contract.envelope import Access
from amber.core.contract.finding import Confidence, Finding, Value
from amber.specialists.reviewer.config import ReadFields
from amber.specialists.reviewer.reader import ReviewerFindingReader

TYPE = "lead_time.rv_reader_test_priced"
register_price_fields(
    PriceFieldSpec(finding_type=TYPE, value_fields=("unit_price",), payload_fields=("price.total",))
)
FIELDS = ReadFields.model_validate(
    {
        "version": "t",
        "basis": "test",
        "specialists": {
            "lead_time_prediction": {
                "prefix": "lead_time",
                "types": {
                    "rv_reader_test_priced": {
                        "payload": ["item_id", "price"],
                        "values": ["item_id", "unit_price"],
                    }
                },
            }
        },
    }
)
FINDING = Finding(
    finding_id="F-SYNRD0000000000000000000001",
    subject_key="SK-RD",
    type=TYPE,
    statement="s",
    severity="info",
    values=[
        Value(field="item_id", value="IT-1", status="ok"),
        Value(field="unit_price", value=12, status="ok"),
    ],
    confidence=Confidence(band="high", kind="extraction", calibration="uncalibrated", method="c"),
    evidence_ids=["E-1"],
    payload={"item_id": "IT-1", "price": {"total": 99}, "secret": 1},
)


class _One:
    def get(self, finding_id: str) -> Finding:
        return FINDING

    def for_result(self, result_id: str) -> list[Finding]:
        return []


def _read(price_view: bool) -> tuple[dict[str, object], list[str]]:
    reader = ReviewerFindingReader(
        _One(), FIELDS, access=Access(roles=["r"], price_view=price_view)
    )
    view = reader.get(FINDING.finding_id)
    assert view is not None
    return view.payload, [v.field for v in view.values]


def test_price_fields_dropped_without_price_view() -> None:
    assert _read(False) == ({"item_id": "IT-1"}, ["item_id"])


def test_allowlist_still_applies_with_price_view() -> None:
    assert _read(True) == ({"item_id": "IT-1", "price": {"total": 99}}, ["item_id", "unit_price"])
