"""Unit tests for the schema snapshot gate's decision (tests/gates/contract_guard.py)."""

from __future__ import annotations

from tests.gates.contract_guard import LABEL, protected_paths, violations

CHANGES = [
    "src/amber/core/contract/envelope.py",
    "schemas/finding.json",
    "ui/src/contract/finding.ts",
    "src/amber/core/store/schema.py",
    "ui/src/panels/index.ts",
    "docs/DOC3-overall.md",
]


def test_protected_paths_are_contract_schemas_and_generated_ui() -> None:
    assert protected_paths(CHANGES) == [
        "schemas/finding.json",
        "src/amber/core/contract/envelope.py",
        "ui/src/contract/finding.ts",
    ]


def test_contract_diff_without_label_fails() -> None:
    assert violations(["src/amber/core/contract/dummy.py"], labels=["", "enhancement"]) == [
        "src/amber/core/contract/dummy.py"
    ]


def test_contract_diff_with_label_passes() -> None:
    assert violations(CHANGES, labels=["enhancement", f" {LABEL}"]) == []


def test_unprotected_diff_passes_without_label() -> None:
    assert violations(["src/amber/core/store/schema.py", "ui/src/panels/x.ts"], labels=[]) == []


def test_lookalike_paths_are_not_protected() -> None:
    assert protected_paths(["src/amber/core/contracts.py", "ui/src/contractor/x.ts"]) == []
