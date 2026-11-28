"""Golden fixtures (fixtures/contract/golden/*.json) validate and round-trip unchanged."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from amber.core.contract.export import all_models
from tests.gates._scan import REPO_ROOT

GOLDEN = sorted((REPO_ROOT / "fixtures" / "contract" / "golden").glob("*.json"))
MODELS: dict[str, type[BaseModel]] = {m.__name__: m for m in all_models()}


def test_golden_fixtures_exist() -> None:
    assert len(GOLDEN) >= 7


@pytest.mark.parametrize("path", GOLDEN, ids=lambda p: p.stem)
def test_golden_fixture_validates_and_roundtrips(path: Path) -> None:
    fixture: dict[str, Any] = json.loads(path.read_text())
    model = MODELS[fixture["model"]]
    instance = model.model_validate(fixture["data"])
    dumped = instance.model_dump(mode="json", by_alias=True, exclude_unset=True)
    assert dumped == fixture["data"]


def test_system_artefact_evidence_uses_sys_document_id() -> None:
    """CR-DOC3-private_deployment-01: SYS-<26> ids and Locator(page=1, table_id=<kind>, row)."""
    envelope = json.loads(
        (REPO_ROOT / "fixtures/contract/golden/envelope_partial.json").read_text()
    )
    (system,) = [e for e in envelope["data"]["evidence"] if e["tier"] == "system_log"]
    assert system["document_id"].startswith("SYS-")
    assert system["locator"]["page"] == 1
    assert system["locator"]["table_id"] == "egress_log"
