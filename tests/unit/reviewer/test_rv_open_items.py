"""Reviewer open-item answer schemas render in the console's form (rjsf needs a `type` beside a
`oneOf` of `const` choices; without it the field shows "Unknown field type")."""

from __future__ import annotations

from typing import Any

import pytest

from amber.specialists.reviewer.open_items import ANSWER_DISPUTE, ANSWER_EVIDENCE


@pytest.mark.parametrize("schema", [ANSWER_DISPUTE, ANSWER_EVIDENCE], ids=["dispute", "evidence"])
def test_every_choice_field_declares_its_type(schema: dict[str, Any]) -> None:
    for name, prop in schema["properties"].items():
        assert "type" in prop, name
        for choice in prop.get("oneOf", []):
            assert isinstance(choice["const"], str), name
        if "oneOf" in prop:
            assert prop["type"] == "string", name
