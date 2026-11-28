"""Gate: one rule source. Root CLAUDE.md imports AGENTS.md; every nested CLAUDE.md is exactly it.

A trimmed copy (scripts/trim-docs.sh) removes some AGENTS.md/CLAUDE.md pairs locally; the pair
check below holds for whatever is present.
"""

from __future__ import annotations

from pathlib import Path

from tests.gates._scan import REPO_ROOT

IMPORT_LINE = "@AGENTS.md"


def _claude_files() -> list[Path]:
    return sorted(
        p
        for p in REPO_ROOT.rglob("CLAUDE.md")
        if ".git" not in p.parts and ".venv" not in p.parts and "node_modules" not in p.parts
    )


def test_root_claude_md_imports_agents_md() -> None:
    first = (REPO_ROOT / "CLAUDE.md").read_text().splitlines()[0]
    assert first.strip() == IMPORT_LINE


def test_root_agents_md_exists() -> None:
    assert (REPO_ROOT / "AGENTS.md").is_file()


def test_every_nested_claude_md_is_exactly_the_import() -> None:
    nested = [p for p in _claude_files() if p.parent != REPO_ROOT]
    assert nested, "expected nested CLAUDE.md files from the kit"
    wrong = [
        p.relative_to(REPO_ROOT).as_posix() for p in nested if p.read_text().strip() != IMPORT_LINE
    ]
    assert not wrong, f"nested CLAUDE.md must be exactly {IMPORT_LINE!r}: {wrong}"


def test_every_claude_md_has_a_sibling_agents_md() -> None:
    orphans = [
        p.relative_to(REPO_ROOT).as_posix()
        for p in _claude_files()
        if not (p.parent / "AGENTS.md").is_file()
    ]
    assert not orphans, f"CLAUDE.md without AGENTS.md beside it: {orphans}"
