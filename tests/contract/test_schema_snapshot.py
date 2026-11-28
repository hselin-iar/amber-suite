"""Schema snapshot (§3.2, §3.13 step 4): generated files match the models; regenerate with
`make schemas`. A change here is a contract change and needs the `contract-change` label."""

from __future__ import annotations

import json

from amber.core.contract import export
from tests.gates._scan import REPO_ROOT


def test_snapshot_matches_models() -> None:
    committed = json.loads((REPO_ROOT / "fixtures" / "schema_snapshot.json").read_text())
    assert committed == export.snapshot(), "schemas are stale: run `make schemas`"


def test_schema_files_match_models() -> None:
    schemas = export.model_schemas()
    on_disk = {p.stem: p for p in (REPO_ROOT / "schemas").glob("*.json")}
    assert set(on_disk) == set(schemas)
    for name, schema in schemas.items():
        assert json.loads(on_disk[name].read_text()) == schema, name


def test_typescript_types_cover_every_model() -> None:
    ts = (REPO_ROOT / "ui" / "src" / "contract" / "index.ts").read_text()
    assert "DO NOT MODIFY IT BY HAND" in ts
    missing = [name for name in export.model_schemas() if f"export interface {name} " not in ts]
    assert not missing, f"ui/src/contract/index.ts lacks {missing}: run `make schemas`"
