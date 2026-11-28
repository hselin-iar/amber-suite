"""L-3: every registry member has a docstring citing its CR or section."""

from __future__ import annotations

import ast
import inspect
import itertools
import re
from enum import StrEnum

import pytest

from amber.core.contract import registries

ENUMS = [
    obj
    for obj in vars(registries).values()
    if isinstance(obj, type) and issubclass(obj, StrEnum) and obj.__module__ == registries.__name__
]
CITATION = re.compile(r"CR-|§2\.|BL-|CO-|SR-|PD-")


def _member_docstrings(cls: type[StrEnum]) -> dict[str, str]:
    tree = ast.parse(inspect.getsource(cls))
    (classdef,) = [n for n in tree.body if isinstance(n, ast.ClassDef)]
    docs: dict[str, str] = {}
    body = classdef.body
    for stmt, nxt in itertools.pairwise(body):
        if (
            isinstance(stmt, ast.Assign)
            and isinstance(stmt.targets[0], ast.Name)
            and isinstance(nxt, ast.Expr)
            and isinstance(nxt.value, ast.Constant)
            and isinstance(nxt.value.value, str)
        ):
            docs[stmt.targets[0].id] = nxt.value.value
    return docs


def test_registries_are_present() -> None:
    names = {e.__name__ for e in ENUMS}
    assert names == {
        "EvidenceSide",
        "EvidenceTier",
        "OpenItemReason",
        "DecisionKind",
        "ErrorCode",
        "RoleAlias",
        "DataClass",
    }


@pytest.mark.parametrize("cls", ENUMS, ids=lambda c: c.__name__)
def test_every_member_cites_its_cr(cls: type[StrEnum]) -> None:
    docs = _member_docstrings(cls)
    missing = [m.name for m in cls if not CITATION.search(docs.get(m.name, ""))]
    assert not missing, f"{cls.__name__} members without a CR docstring: {missing}"


def test_handoff_reason_pattern() -> None:
    pattern = re.compile(registries.HANDOFF_REASON_PATTERN)
    assert pattern.search("PD-HO-1")
    assert pattern.search("REVIEW_REQUESTED")
    assert not pattern.search("pd-ho-1")
    assert not pattern.search("REVIEW")
