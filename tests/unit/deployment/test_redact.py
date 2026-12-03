"""redact.py (DOC3-private_deployment §P.3.3 PD-18): hybrid only, mask/drop, value-free map hash."""

from __future__ import annotations

import copy
import json
from typing import Any

import pytest

from amber.deployment.config import HybridRedactionTable, load_hybrid_redaction
from amber.deployment.redact import MASK_TOKEN, RedactionRefused, apply
from tests.unit.deployment.dp_helpers import CONFIG

TABLE = HybridRedactionTable.model_validate(
    {
        "version": "syn-1",
        "basis": "synthetic",
        "rules": [
            {"field_path": "project.owner", "action": "mask", "basis": "synthetic"},
            {"field_path": "project.contacts.*", "action": "drop", "basis": "synthetic"},
            {"field_path": "lines.note", "action": "mask", "basis": "synthetic"},
        ],
    }
)
PAYLOAD: dict[str, Any] = {
    "project": {
        "name": "SYN-P1",
        "owner": "Synthetic Owner LLC",
        "contacts": {"email": "syn@example.invalid", "phone": "555-0100"},
    },
    "lines": [{"note": "syn note A", "qty": 1}, {"note": "syn note B", "qty": 2}],
}


def test_hybrid_redaction() -> None:
    result = apply(PAYLOAD, TABLE, profile_kind="hybrid")
    assert result.payload == {
        "project": {"name": "SYN-P1", "owner": MASK_TOKEN, "contacts": {}},
        "lines": [{"note": MASK_TOKEN, "qty": 1}, {"note": MASK_TOKEN, "qty": 2}],
    }
    assert result.fields_masked == 5
    assert result.redaction_map_hash.startswith("sha256:")


def test_private_never_redacts() -> None:
    with pytest.raises(RedactionRefused, match="hybrid only"):
        apply(PAYLOAD, TABLE, profile_kind="private")


def test_cloud_never_redacts() -> None:
    with pytest.raises(RedactionRefused, match="hybrid only"):
        apply(PAYLOAD, TABLE, profile_kind="cloud")


def test_map_hash_is_stable_and_value_free() -> None:
    first = apply(PAYLOAD, TABLE, profile_kind="hybrid")
    other_values = json.loads(
        json.dumps(PAYLOAD).replace("Synthetic Owner LLC", "Another").replace("syn note", "x")
    )
    second = apply(other_values, TABLE, profile_kind="hybrid")
    assert first.redaction_map_hash == second.redaction_map_hash
    reordered = {"lines": PAYLOAD["lines"], "project": PAYLOAD["project"]}
    assert apply(reordered, TABLE, profile_kind="hybrid").redaction_map_hash == (
        first.redaction_map_hash
    )
    fewer = apply({"project": {"owner": "x"}}, TABLE, profile_kind="hybrid")
    assert fewer.redaction_map_hash != first.redaction_map_hash


def test_input_is_not_mutated() -> None:
    before = copy.deepcopy(PAYLOAD)
    apply(PAYLOAD, TABLE, profile_kind="hybrid")
    assert before == PAYLOAD


def test_shipped_placeholder_table_masks_nothing() -> None:
    table = load_hybrid_redaction(CONFIG / "deployment" / "hybrid_redaction.yaml")
    result = apply(PAYLOAD, table, profile_kind="hybrid")
    assert result.payload == PAYLOAD
    assert result.fields_masked == 0
