import pytest

from amber.core.specialist_answers import answer_error, answer_schema


@pytest.mark.parametrize(
    ("reason", "valid", "invalid"),
    [
        ("MATERIAL_DEVIATION_RULING", {"decision": "material"}, {"decision": "other"}),
        ("REVIEW_CHALLENGE", {"decision": "upheld"}, {"decision": "skip"}),
        (
            "EXPIRY_BEFORE_MILESTONE",
            {"renewed_valid_until": "2030-02-28"},
            {"renewed_valid_until": "2030-02-30"},
        ),
        ("VALIDITY_EXPIRED", {"renewed_valid_until": "2030-05-01"}, {"renewed_valid_until": "bad"}),
        ("VALIDITY_EXPIRED", {"document_id": "DOC-QUOTE-2"}, {"document_id": ""}),
        (
            "PLUG_BASIS_NEEDED",
            {"amount": 25, "currency": "USD"},
            {"amount": "25", "currency": "USD"},
        ),
        (
            "PLUG_BASIS_NEEDED",
            {"amount": 25.5, "currency": "EUR", "unit": "lot"},
            {"amount": -10, "currency": "usd"},
        ),
        (
            "ALL_SILENT_LINE",
            {"decision": "plug", "amount": 100, "currency": "USD", "unit": "each"},
            {"decision": "accept"},
        ),
        (
            "EXPOSURE_UNQUANTIFIED",
            {"decision": "capped", "cap_amount": 5, "unit": "%"},
            {"decision": "capped", "cap_amount": -1},
        ),
        ("DOCUMENT_MISSING", {"document_id": "DOC-SYN"}, {"document_id": ""}),
        ("OTHER", {"note": "An explanation"}, {"note": False}),
    ],
)
def test_open_item_answer_validation(
    reason: str, valid: dict[str, object], invalid: dict[str, object]
) -> None:
    schema = answer_schema(reason)
    assert answer_error(schema, valid) is None
    assert answer_error(schema, invalid)


def test_shorthand_pipe_and_numeric_unit_validation() -> None:
    pipe_schema = {"source_of_truth": "schedule|po_log|supplied", "date": "date"}
    assert answer_error(pipe_schema, {"source_of_truth": "po_log", "date": "2026-05-15"}) is None
    assert answer_error(pipe_schema, {"source_of_truth": "guess", "date": "2026-05-15"}) is not None
    assert (
        answer_error(pipe_schema, {"source_of_truth": "po_log", "date": "2026-02-30"}) is not None
    )

    dev_schema = {"offered_value": "number", "unit": "string", "document_id": "string"}
    assert (
        answer_error(dev_schema, {"offered_value": 65.5, "unit": "dBA", "document_id": "DOC-1"})
        is None
    )
    assert answer_error(dev_schema, {"offered_value": float("nan"), "unit": "dBA"}) is not None
    assert answer_error(dev_schema, {"offered_value": 65, "document_id": "   "}) is not None
