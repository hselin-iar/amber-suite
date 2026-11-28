"""Gate: the DOC3-overall §3.1 tree exists, and every package declares its public names."""

from __future__ import annotations

import ast

import pytest

from tests.gates._scan import AMBER_ROOT, REPO_ROOT

CORE_PACKAGES = (
    "contract",
    "domain",
    "evidence",
    "ingest",
    "verifier",
    "store",
    "agent",
    "tools",
    "llm",
    "coordinator",
    "events",
    "fetch",
)
CORE_MODULES = ("specialist", "ports", "errors", "wiring")
SPECIALISTS = (
    "bid_leveling",
    "compliance",
    "schedule_risk",
    "lead_time",
    "prequal",
    "product_discovery",
    "vendor_discovery",
    "reviewer",
)
TOP_PACKAGES = ("core", "specialists", "deployment", "servers", "generator", "eval")

PACKAGES = (
    "",
    *TOP_PACKAGES,
    *(f"core/{p}" for p in CORE_PACKAGES),
    *(f"specialists/{s}" for s in SPECIALISTS),
)


@pytest.mark.parametrize("package", PACKAGES)
def test_package_declares_public_names(package: str) -> None:
    init = AMBER_ROOT / package / "__init__.py"
    assert init.is_file(), f"missing package {init.relative_to(REPO_ROOT)}"
    tree = ast.parse(init.read_text())
    declared = [
        node
        for node in tree.body
        if isinstance(node, ast.AnnAssign | ast.Assign)
        and any(
            isinstance(t, ast.Name) and t.id == "__all__"
            for t in (node.targets if isinstance(node, ast.Assign) else [node.target])
        )
    ]
    assert declared, f"{init.relative_to(REPO_ROOT)} must declare __all__ (its public names)"


@pytest.mark.parametrize("module", CORE_MODULES)
def test_core_module_exists(module: str) -> None:
    assert (AMBER_ROOT / "core" / f"{module}.py").is_file()


@pytest.mark.parametrize(
    "path",
    [
        "config/profiles",
        "config/jurisdictions",
        "config/models.yaml",
        "config/sources.yaml",
        "config/licences.yaml",
        "docs/adr",
        "tests/unit",
        "tests/contract",
        "tests/integration",
        "tests/e2e",
        "tests/gates",
        "tests/fakes",
        "pyproject.toml",
        "uv.lock",
        "Makefile",
        ".importlinter",
        ".github/workflows/gates.yml",
        ".github/pull_request_template.md",
        "scripts/trim-docs.sh",
    ],
)
def test_scaffold_path_exists(path: str) -> None:
    assert (REPO_ROOT / path).exists(), f"missing {path}"


def test_pr_template_carries_evidence_block_and_label() -> None:
    template = (REPO_ROOT / ".github/pull_request_template.md").read_text()
    assert "Evidence" in template
    assert "contract-change" in template
