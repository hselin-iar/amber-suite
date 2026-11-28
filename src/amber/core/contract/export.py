"""JSON Schema / TypeScript / snapshot generation (DOC3-overall §3.2; `make schemas`).

`build_all()` writes:
  schemas/<Model>.json          JSON Schema 2020-12 per model (MCP and HTTP)
  ui/src/contract/index.ts      TypeScript types (json-schema-to-typescript) — never hand-edited
  fixtures/schema_snapshot.json sha256 per model schema; CI compares it (schema snapshot test)
Task models are discovered from every module in `amber.core.contract.tasks` (`__all__`).
"""

from __future__ import annotations

import hashlib
import importlib
import json
import pkgutil
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Final, cast

from pydantic import BaseModel
from pydantic.json_schema import models_json_schema

from amber.core.contract import tasks
from amber.core.contract.base import SCHEMA_VERSION
from amber.core.contract.decisions import HumanDecision
from amber.core.contract.envelope import (
    Access,
    Assumption,
    CheckRun,
    DependsOn,
    Envelope,
    ErrorItem,
    HandoffRequest,
    ModelRuntime,
    OpenItem,
    Options,
    Request,
    Review,
    RunInfo,
    SpecialistRef,
)
from amber.core.contract.events import CORE_EVENT_PAYLOADS, RunEvent, TraceBlobRef
from amber.core.contract.evidence import Evidence, FetchReceipt, Locator, Normalized
from amber.core.contract.finding import Confidence, Finding, Interval, Value
from amber.core.contract.shared_types import Money, Quantity, Region

__all__ = [
    "JSON2TS",
    "LOCKED_MODELS",
    "all_models",
    "build_all",
    "model_schemas",
    "schema_digest",
    "snapshot",
]

JSON2TS: Final = "json-schema-to-typescript@16.0.0"
"""Pinned TS generator (MIT), run through npx."""

REPO_ROOT: Final = Path(__file__).resolve().parents[4]

LOCKED_MODELS: Final[tuple[type[BaseModel], ...]] = (
    Region,
    Quantity,
    Money,
    Locator,
    Normalized,
    Evidence,
    FetchReceipt,
    Interval,
    Confidence,
    Value,
    Finding,
    Access,
    OpenItem,
    HandoffRequest,
    Assumption,
    CheckRun,
    DependsOn,
    Review,
    ErrorItem,
    ModelRuntime,
    RunInfo,
    Options,
    Request,
    SpecialistRef,
    Envelope,
    HumanDecision,
    RunEvent,
    TraceBlobRef,
    *dict.fromkeys(CORE_EVENT_PAYLOADS.values()),
)


def task_models() -> list[type[BaseModel]]:
    """Every BaseModel listed in `__all__` of a module in amber.core.contract.tasks."""
    found: list[type[BaseModel]] = []
    for info in pkgutil.iter_modules(tasks.__path__, prefix=f"{tasks.__name__}."):
        module = importlib.import_module(info.name)
        for name in getattr(module, "__all__", ()):
            obj = getattr(module, name)
            if isinstance(obj, type) and issubclass(obj, BaseModel):
                found.append(obj)
    return found


def all_models() -> list[type[BaseModel]]:
    models = [*LOCKED_MODELS, *task_models()]
    names = [m.__name__ for m in models]
    duplicates = sorted({n for n in names if names.count(n) > 1})
    if duplicates:
        raise ValueError(f"duplicate contract model names: {duplicates}")
    return models


def model_schemas() -> dict[str, dict[str, Any]]:
    """Model name -> JSON Schema (2020-12, validation mode), sorted by name."""
    return {m.__name__: m.model_json_schema() for m in sorted(all_models(), key=_name)}


def schema_digest(schema: dict[str, Any]) -> str:
    canonical = json.dumps(schema, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def snapshot() -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "models": {name: schema_digest(s) for name, s in model_schemas().items()},
    }


def _name(model: type[BaseModel]) -> str:
    return model.__name__


def _dump(value: Any) -> str:
    return json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def _strip_property_titles(node: Any) -> Any:
    """Drop titles on properties: json-schema-to-typescript turns each into a type alias that can
    shadow a model name (e.g. `Envelope.evidence` titled "Evidence")."""
    if isinstance(node, list):
        return [_strip_property_titles(v) for v in cast(list[Any], node)]
    if not isinstance(node, dict):
        return node
    out: dict[str, Any] = {}
    for key, value in cast(dict[str, Any], node).items():
        if key == "properties" and isinstance(value, dict):
            props = cast(dict[str, dict[str, Any]], value)
            out[key] = {
                name: {k: _strip_property_titles(v) for k, v in spec.items() if k != "title"}
                for name, spec in props.items()
            }
        else:
            out[key] = _strip_property_titles(value)
    return out


def _combined_schema() -> dict[str, Any]:
    models = sorted(all_models(), key=_name)
    _, combined = models_json_schema([(m, "validation") for m in models], title="AmberContract")
    return _strip_property_titles(combined)


def _write_typescript(out: Path) -> None:
    npx = shutil.which("npx")
    if npx is None:
        raise SystemExit("make schemas: npx not found (Node.js is needed for the TS types)")
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "contract.json"
        src.write_text(_dump(_combined_schema()))
        cmd = [npx, "--yes", JSON2TS, "--input", str(src), "--output", str(out)]
        cmd += ["--unreachableDefinitions", "--additionalProperties", "false"]
        subprocess.run(cmd, check=True)


def build_all(root: Path = REPO_ROOT) -> None:
    """Write schemas/*.json, ui/src/contract/index.ts and fixtures/schema_snapshot.json."""
    schemas_dir = root / "schemas"
    if schemas_dir.exists():
        for stale in schemas_dir.glob("*.json"):
            stale.unlink()
    schemas_dir.mkdir(parents=True, exist_ok=True)
    schemas = model_schemas()
    for name, schema in schemas.items():
        (schemas_dir / f"{name}.json").write_text(_dump(schema))
    ts_dir = root / "ui" / "src" / "contract"
    ts_dir.mkdir(parents=True, exist_ok=True)
    _write_typescript(ts_dir / "index.ts")
    (root / "fixtures" / "schema_snapshot.json").write_text(_dump(snapshot()))
    print(f"make schemas: {len(schemas)} schemas, ui/src/contract/index.ts, snapshot")


if __name__ == "__main__":
    build_all()
    sys.exit(0)
