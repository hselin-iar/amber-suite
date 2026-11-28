"""Gate: LiteLLM is banned (config/AGENTS.md, DOC3-overall §3.7). No import, no dependency."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path
from typing import Any, cast

from tests.gates._scan import REPO_ROOT, SRC_ROOT, find_imports, iter_python_files, rel

BANNED = ("litellm",)
SCANNED = (SRC_ROOT, REPO_ROOT / "tests")


def _requirement_name(requirement: str) -> str:
    match = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", requirement)
    return match.group(1).lower().replace("_", "-") if match else ""


def _declared_dependencies(pyproject: dict[str, Any]) -> list[str]:
    project = cast(dict[str, Any], pyproject.get("project", {}))
    reqs: list[str] = list(project.get("dependencies", []))
    for group in cast(dict[str, list[str]], project.get("optional-dependencies", {})).values():
        reqs.extend(group)
    for group in cast(dict[str, list[Any]], pyproject.get("dependency-groups", {})).values():
        reqs.extend(r for r in group if isinstance(r, str))
    return [_requirement_name(r) for r in reqs]


def _locked_packages(lock: dict[str, Any]) -> list[str]:
    packages = cast(list[dict[str, Any]], lock.get("package", []))
    return [str(p.get("name", "")).lower() for p in packages]


def litellm_import_hits(paths: list[Path]) -> list[str]:
    hits: list[str] = []
    for path in paths:
        for hit in find_imports(path.read_text(), path, BANNED):
            hits.append(f"{rel(hit.path)}:{hit.line} imports {hit.module}")
    return hits


def test_no_litellm_import_in_source_or_tests() -> None:
    hits = litellm_import_hits(list(iter_python_files(*SCANNED)))
    assert not hits, "LiteLLM is banned (AP-07):\n" + "\n".join(hits)


def test_no_litellm_dependency_declared() -> None:
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text())
    assert "litellm" not in _declared_dependencies(pyproject)


def test_no_litellm_in_lockfile() -> None:
    lock = tomllib.loads((REPO_ROOT / "uv.lock").read_text())
    assert "litellm" not in _locked_packages(lock)


def test_gate_detects_a_planted_import(tmp_path: Path) -> None:
    planted = tmp_path / "planted.py"
    planted.write_text(
        "import litellm\n"
        "from litellm import completion\n"
        "import importlib\n"
        "importlib.import_module('litellm.router')\n"
    )
    assert len(litellm_import_hits([planted])) >= 3
