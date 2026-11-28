"""Approval-vocabulary test (DOC3-overall §3.2; DOC2-overall §2.5; ruling R2).

Scans every StrEnum and every Literal value reachable from `amber.core.contract` (module-level
aliases and model field annotations, task modules included) for the forbidden words: approved,
equivalent, qualified, licensed, guaranteed, certified_compliant (§3.2), plus awarded and
accepted (AGENTS.md). "firm" replaces "guaranteed" (R2).

Exemptions, and why:
- The two L-2 `MilestoneEvent` members `SUBMITTAL_APPROVED` and `ACCEPTED`: they name schedule
  milestones (DOC2-lead_time §S.6), not decisions (DOC4.md §4.5). They are exempt only inside a
  Literal drawn from `ClockStart` / `MilestoneEvent`.
- The L-2 `BidClockPhrase` member `after_approved_drawings` (CR-DOC3-lead_time-01): the raw bid
  clock phrase that maps to SUBMITTAL_APPROVED. A2 names only the two MilestoneEvent members; this
  third one is locked L-2 text and is recorded as an open ruling in docs/adr/0001.
"""

from __future__ import annotations

import importlib
import pkgutil
import re
import types
from collections.abc import Iterator
from enum import StrEnum
from typing import Annotated, Any, Literal, Union, get_args, get_origin

from pydantic import BaseModel

import amber.core.contract as contract
from amber.core.contract.shared_types import BidClockPhrase, ClockStart

FORBIDDEN = frozenset(
    {"approved", "equivalent", "qualified", "licensed", "guaranteed", "awarded", "accepted"}
)
FORBIDDEN_PHRASES = (("certified", "compliant"),)
MILESTONE_VALUES = frozenset(get_args(get_args(ClockStart)[0])) | {"UNKNOWN"}
EXEMPT_MILESTONES = frozenset({"SUBMITTAL_APPROVED", "ACCEPTED"})
EXEMPT_BID_PHRASES = frozenset({"after_approved_drawings"})
BID_PHRASE_VALUES = frozenset(get_args(BidClockPhrase))


def _words(text: str) -> list[str]:
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    return [w for w in re.split(r"[^a-z]+", spaced.lower()) if w]


def forbidden_in(text: str) -> set[str]:
    words = _words(text)
    found = {w for w in words if w in FORBIDDEN}
    for phrase in FORBIDDEN_PHRASES:
        n = len(phrase)
        if any(tuple(words[i : i + n]) == phrase for i in range(len(words) - n + 1)):
            found.add("_".join(phrase))
    return found


def _literal_exempt(value: str, siblings: frozenset[str]) -> bool:
    if value in EXEMPT_MILESTONES and siblings <= MILESTONE_VALUES:
        return True
    return value in EXEMPT_BID_PHRASES and siblings <= BID_PHRASE_VALUES


def scan_enum(cls: type[StrEnum]) -> list[str]:
    hits: list[str] = []
    for member in cls:
        if found := forbidden_in(member.name) | forbidden_in(member.value):
            hits.append(f"{cls.__name__}.{member.name}={member.value!r}: {sorted(found)}")
    return hits


def scan_literal(values: tuple[Any, ...], where: str) -> list[str]:
    strings = frozenset(v for v in values if isinstance(v, str))
    return [
        f"{where} Literal {v!r}: {sorted(found)}"
        for v in sorted(strings)
        if (found := forbidden_in(v)) and not _literal_exempt(v, strings)
    ]


def _walk_type(tp: Any, where: str, seen: set[int]) -> Iterator[str]:
    origin = get_origin(tp)
    if origin is Literal:
        yield from scan_literal(get_args(tp), where)
        return
    if origin is Annotated:
        yield from _walk_type(get_args(tp)[0], where, seen)
        return
    if origin in (Union, types.UnionType, list, tuple, dict):
        for arg in get_args(tp):
            yield from _walk_type(arg, where, seen)
        return
    if hasattr(tp, "__value__"):
        yield from _walk_type(tp.__value__, where, seen)
        return
    if isinstance(tp, type) and issubclass(tp, StrEnum):
        yield from scan_enum(tp)
    elif isinstance(tp, type) and issubclass(tp, BaseModel) and id(tp) not in seen:
        seen.add(id(tp))
        for name, info in tp.model_fields.items():
            yield from _walk_type(info.annotation, f"{tp.__name__}.{name}", seen)


def contract_hits() -> list[str]:
    hits: list[str] = []
    seen: set[int] = set()
    modules = [contract] + [
        importlib.import_module(m.name)
        for m in pkgutil.walk_packages(contract.__path__, prefix=f"{contract.__name__}.")
    ]
    for module in modules:
        for name, obj in vars(module).items():
            if name.startswith("_"):
                continue
            hits.extend(_walk_type(obj, f"{module.__name__}.{name}", seen))
    return sorted(set(hits))


def test_contract_has_no_approval_vocabulary() -> None:
    hits = contract_hits()
    assert not hits, "forbidden approval vocabulary (use 'firm' where DOC3 says so):\n" + "\n".join(
        hits
    )


def test_planted_approved_member_fails() -> None:
    class PlantedStatus(StrEnum):
        FIRM = "firm"
        APPROVED = "approved"

    assert scan_enum(PlantedStatus) == ["PlantedStatus.APPROVED='approved': ['approved']"]


def test_planted_literals_fail_and_phrases_are_caught() -> None:
    assert scan_literal(("firm", "equivalent"), "x") == ["x Literal 'equivalent': ['equivalent']"]
    assert forbidden_in("CERTIFIED_COMPLIANT") == {"certified_compliant"}
    assert forbidden_in("isLicensed") == {"licensed"}
    assert forbidden_in("prequalified_source") == set()


def test_exemption_is_exactly_the_milestone_members() -> None:
    milestone = tuple(get_args(get_args(ClockStart)[0]))
    assert scan_literal(milestone, "MilestoneEvent") == []
    flagged = scan_literal(("SUBMITTAL_APPROVED", "ACCEPTED", "firm"), "Elsewhere")
    assert len(flagged) == 2, "the exemption must not apply outside MilestoneEvent"
    assert scan_literal(("after_approved_drawings", "status_approved"), "x") == [
        "x Literal 'after_approved_drawings': ['approved']",
        "x Literal 'status_approved': ['approved']",
    ]
