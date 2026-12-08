import pytest

from amber.core.specialist_answers import answer_error, answer_schema


@pytest.mark.parametrize(
    ("reason", "valid", "invalid"),
    [
        ("MATERIAL_DEVIATION_RULING", {"decision": "material"}, {"decision": "other"}),
        (
            "EXPIRY_BEFORE_MILESTONE",
            {"renewed_valid_until": "2030-02-28"},
            {"renewed_valid_until": "2030-02-30"},
        ),
        (
            "PLUG_BASIS_NEEDED",
            {"amount": 25, "currency": "USD"},
            {"amount": "25", "currency": "USD"},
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
