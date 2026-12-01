"""Gate: only `core/llm` imports a model SDK, and `openai` is the only provider SDK declared.

DOC3-overall §3.7 dependency rule: only `openai`, `httpx` and, optionally, `any-llm-sdk`; LiteLLM
is banned; no provider SDK is imported outside `core/llm`. `test_no_raw_http_clients` covers
`src/amber`; this gate also scans `tests/` and `scripts/` and the declared dependencies.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path
from typing import Any, cast

from tests.gates._scan import AMBER_ROOT, REPO_ROOT, find_imports, iter_python_files, rel

PROVIDER_SDKS = (
    "openai",
    "anthropic",
    "google.genai",
    "google.generativeai",
    "vertexai",
    "mistralai",
    "cohere",
    "ollama",
    "groq",
    "together",
    "litellm",
    "any_llm",
    "boto3",
)
"""Import names. boto3 is listed for Bedrock: nothing in this suite needs AWS."""

BANNED_DISTRIBUTIONS = {
    "anthropic",
    "google-genai",
    "google-generativeai",
    "vertexai",
    "mistralai",
    "cohere",
    "ollama",
    "groq",
    "together",
    "litellm",
    "boto3",
}
LLM_ROOT = AMBER_ROOT / "core" / "llm"
SCANNED = (REPO_ROOT / "src", REPO_ROOT / "tests", REPO_ROOT / "scripts")


def sdk_import_hits(paths: list[Path]) -> list[str]:
    hits: list[str] = []
    for path in paths:
        if path.is_relative_to(LLM_ROOT):
            continue
        hits.extend(
            f"{rel(h.path)}:{h.line} imports {h.module}"
            for h in find_imports(path.read_text(), path, PROVIDER_SDKS)
        )
    return hits


def _name(requirement: str) -> str:
    match = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", requirement)
    return match.group(1).lower().replace("_", "-") if match else ""


def declared(pyproject: dict[str, Any]) -> set[str]:
    project = cast(dict[str, Any], pyproject.get("project", {}))
    reqs: list[str] = list(project.get("dependencies", []))
    for group in cast(dict[str, list[str]], project.get("optional-dependencies", {})).values():
        reqs.extend(group)
    for group in cast(dict[str, list[Any]], pyproject.get("dependency-groups", {})).values():
        reqs.extend(r for r in group if isinstance(r, str))
    return {_name(r) for r in reqs}


def test_no_model_sdk_import_outside_core_llm() -> None:
    paths = [p for root in SCANNED if root.exists() for p in iter_python_files(root)]
    hits = sdk_import_hits(paths)
    assert not hits, "model SDK imported outside core/llm (AP-06, AP-07):\n" + "\n".join(hits)


def test_openai_is_the_only_provider_sdk_declared() -> None:
    deps = declared(tomllib.loads((REPO_ROOT / "pyproject.toml").read_text()))
    assert not deps & BANNED_DISTRIBUTIONS, sorted(deps & BANNED_DISTRIBUTIONS)
    assert "openai" in deps


def test_core_llm_is_where_openai_is_imported() -> None:
    importers = {
        rel(p) for p in iter_python_files(AMBER_ROOT) if find_imports(p.read_text(), p, ("openai",))
    }
    assert importers
    assert all(p.startswith("src/amber/core/llm/") for p in importers), importers


def test_gate_flags_planted_imports_in_tests_and_scripts(tmp_path: Path) -> None:
    planted = "import anthropic\nfrom litellm import completion\nfrom openai import OpenAI\n"
    flagged = {
        h.split(" imports ")[1].split(".")[0] for h in sdk_import_hits([_write(tmp_path, planted)])
    }
    assert flagged == {"anthropic", "litellm", "openai"}
    for where in ("tests/unit", "scripts", "src/amber/specialists/compliance"):
        roots = [r for r in SCANNED if (REPO_ROOT / where).is_relative_to(r)]
        assert roots, f"{where} is not scanned"


def test_gate_flags_a_planted_dependency() -> None:
    assert declared({"project": {"dependencies": ["anthropic>=0.40"]}}) & BANNED_DISTRIBUTIONS


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "planted.py"
    path.write_text(text)
    return path
