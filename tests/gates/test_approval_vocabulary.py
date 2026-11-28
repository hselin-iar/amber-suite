"""Gate slot: approval vocabulary (AGENTS.md NEVER list; core/contract/AGENTS.md).

No enum member, enum value or `Literal[...]` value under `src/amber` may use approved, equivalent,
qualified, guaranteed, awarded or accepted. The one named exception is the `MilestoneEvent` members
`SUBMITTAL_APPROVED` and `ACCEPTED`, which name schedule events (DOC4.md §4.5).

This is the A1 slot: it covers enums and literals. Statements and prompt outputs are checked where
they are produced, by the steps that build them.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from tests.gates._scan import AMBER_ROOT, iter_python_files, rel

BANNED = frozenset({"approved", "equivalent", "qualified", "guaranteed", "awarded", "accepted"})
ALLOWED = frozenset({("MilestoneEvent", "SUBMITTAL_APPROVED"), ("MilestoneEvent", "ACCEPTED")})


def _words(text: str) -> set[str]:
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    return {w for w in re.split(r"[^a-z]+", spaced.lower()) if w}


def _banned_in(text: str) -> set[str]:
    return _words(text) & BANNED


def _is_enum_class(node: ast.ClassDef) -> bool:
    for base in node.bases:
        name = base.id if isinstance(base, ast.Name) else getattr(base, "attr", "")
        if name.endswith("Enum") or name in {"Flag", "IntFlag"}:
            return True
    return False


def _enum_hits(node: ast.ClassDef, path: Path) -> list[str]:
    hits: list[str] = []
    for stmt in node.body:
        if not isinstance(stmt, ast.Assign | ast.AnnAssign):
            continue
        targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
        for target in targets:
            if not isinstance(target, ast.Name) or (node.name, target.id) in ALLOWED:
                continue
            texts = [target.id]
            if isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
                texts.append(stmt.value.value)
            for text in texts:
                if found := _banned_in(text):
                    hits.append(f"{rel(path)}:{stmt.lineno} {node.name}.{target.id}: {found}")
    return hits


def _literal_hits(node: ast.Subscript, path: Path) -> list[str]:
    name = node.value.id if isinstance(node.value, ast.Name) else getattr(node.value, "attr", "")
    if name != "Literal":
        return []
    hits: list[str] = []
    for const in ast.walk(node.slice):
        if (
            isinstance(const, ast.Constant)
            and isinstance(const.value, str)
            and (found := _banned_in(const.value))
        ):
            hits.append(f"{rel(path)}:{node.lineno} Literal[{const.value!r}]: {found}")
    return hits


def vocabulary_hits(source: str, path: Path) -> list[str]:
    hits: list[str] = []
    for node in ast.walk(ast.parse(source, filename=str(path))):
        if isinstance(node, ast.ClassDef) and _is_enum_class(node):
            hits.extend(_enum_hits(node, path))
        elif isinstance(node, ast.Subscript):
            hits.extend(_literal_hits(node, path))
    return hits


def test_no_approval_vocabulary_in_enums_or_literals() -> None:
    hits = [h for p in iter_python_files(AMBER_ROOT) for h in vocabulary_hits(p.read_text(), p)]
    assert not hits, "approval vocabulary is banned (AP-01); use 'firm' where DOC3 says so:\n" + (
        "\n".join(hits)
    )


PROBE = Path("probe.py")


def test_slot_flags_enum_members_values_and_literals() -> None:
    source = (
        "from enum import StrEnum\n"
        "from typing import Literal\n"
        "class Status(StrEnum):\n"
        "    APPROVED = 'approved'\n"
        "    FIRM = 'firm'\n"
        "    isAccepted = 'x'\n"
        "Verdict = Literal['equivalent', 'firm']\n"
    )
    hits = vocabulary_hits(source, PROBE)
    assert len(hits) == 4, hits


def test_slot_allows_milestone_events_and_unrelated_words() -> None:
    source = (
        "from enum import Enum\n"
        "class MilestoneEvent(Enum):\n"
        "    SUBMITTAL_APPROVED = 'submittal_approved'\n"
        "    ACCEPTED = 'accepted'\n"
        "class Status(Enum):\n"
        "    PREQUALIFIED_SOURCE = 'prequalified_source'\n"
        "    FIRM = 'firm'\n"
    )
    assert vocabulary_hits(source, PROBE) == []
