"""OutputScanner: PD-7 secret patterns, PD-11 canaries, the INV-6 long-token rule and the PD-12
instruction flag (DOC3-private_deployment §P.3.2, §P.3.3, §P.8).

A hit carries an id, a location and a count, never the matched text, a canary value or any
slice of the input; that holds for its repr and for every exception raised here. A location is
a path into the scanned object (`$`, `$.field`, `$[2]`); a key that is not a plain identifier is
shown by its position (`$.#3`), because a free-form key can itself be content.
Secrets compile into one regex alternation; canaries are plain substrings grouped by length.
PD-12 only flags; nothing here blocks.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

from amber.deployment.config import Canary, CanarySet, SecretPatternSet

_PLAIN_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


@dataclass(frozen=True)
class SecretHit:
    pattern_id: str
    location: str
    count: int


@dataclass(frozen=True)
class CanaryHit:
    canary_set_id: str
    canary_id: str
    home_scope_id: str
    """The scope the canary was planted in."""
    found_scope_id: str
    """The scope of the scanned artefact (never equal to `home_scope_id`)."""
    location: str
    count: int


@dataclass(frozen=True)
class InstructionFlag:
    """PD-12: instruction-like text; a flag, never a block."""

    rule_id: str
    """`"PD-12:<n>"`: index of the pattern in `limits.instruction_patterns`."""
    location: str
    count: int


@dataclass(frozen=True)
class LongTokenHit:
    """INV-6: a run of non-space characters longer than the configured token length."""

    location: str
    count: int


def walk_strings(obj: Any, path: str = "$") -> Iterator[tuple[str, str]]:
    """(location, text) for every string in a str / JSON-like dict or list, keys included."""
    if isinstance(obj, str):
        yield path, obj
    elif isinstance(obj, Mapping):
        for i, (key, value) in enumerate(cast("Mapping[Any, Any]", obj).items()):
            name = str(key)
            child = f"{path}.{name}" if _PLAIN_KEY.match(name) else f"{path}.#{i}"
            yield child, name
            yield from walk_strings(value, child)
    elif isinstance(obj, (list, tuple)):
        for i, value in enumerate(cast("Sequence[Any]", obj)):
            yield from walk_strings(value, f"{path}[{i}]")


class OutputScanner:
    def __init__(
        self,
        patterns: SecretPatternSet,
        canaries: CanarySet,
        *,
        token_length: int,
        instruction_patterns: Sequence[str],
    ) -> None:
        if token_length < 1:
            raise ValueError("token_length must be positive")
        self._pattern_ids = [p.pattern_id for p in patterns.patterns]
        self._secrets = _compile(
            [p.regex for p in patterns.patterns], self._pattern_ids, "secret pattern"
        )
        self._canary_set_id = canaries.canary_set_id
        by_length: dict[int, list[Canary]] = {}
        for canary in canaries.canaries:
            by_length.setdefault(len(canary.value), []).append(canary)
        self._canaries = sorted(by_length.items())
        self._long_token = re.compile(rf"\S{{{token_length + 1},}}")
        ids = [f"PD-12:{i}" for i in range(len(instruction_patterns))]
        self._instructions = [
            (rule_id, _compile([pattern], [rule_id], "instruction pattern"))
            for rule_id, pattern in zip(ids, instruction_patterns, strict=True)
        ]

    def scan_secrets(self, obj: Any) -> list[SecretHit]:
        if self._secrets is None:
            return []
        counts: Counter[tuple[str, str]] = Counter()
        for location, text in walk_strings(obj):
            for match in self._secrets.finditer(text):
                group = match.lastgroup
                if group is not None:
                    counts[(self._pattern_ids[int(group[1:])], location)] += 1
        return [SecretHit(pid, loc, n) for (pid, loc), n in sorted(counts.items())]

    def scan_canaries(self, obj: Any, home_scope: str) -> list[CanaryHit]:
        """Canaries of any scope other than `home_scope` (the scanned artefact's scope) that
        occur in `obj`. A canary in its own scope is where it was planted, not a leak."""
        hits: list[CanaryHit] = []
        for location, text in walk_strings(obj):
            for length, group in self._canaries:
                if length > len(text):
                    break
                for canary in group:
                    if canary.scope_id == home_scope:
                        continue
                    n = text.count(canary.value)
                    if n:
                        hits.append(
                            CanaryHit(
                                self._canary_set_id,
                                canary.canary_id,
                                canary.scope_id,
                                home_scope,
                                location,
                                n,
                            )
                        )
        return sorted(hits, key=lambda h: (h.canary_id, h.location))

    def long_tokens(
        self, obj: Any, *, enumerated_fields: frozenset[str] = frozenset()
    ) -> list[LongTokenHit]:
        """INV-6: tokens longer than the limit outside the enumerated fields (top-level keys of
        a mapping whose values are known ids or hashes)."""
        hits: list[LongTokenHit] = []
        items: list[tuple[str, Any]]
        if isinstance(obj, Mapping):
            mapping = cast("Mapping[Any, Any]", obj)
            items = [(str(k), v) for k, v in mapping.items() if str(k) not in enumerated_fields]
            scan: Any = dict(items)
        else:
            scan = obj
        for location, text in walk_strings(scan):
            n = len(self._long_token.findall(text))
            if n:
                hits.append(LongTokenHit(location, n))
        return hits

    def flag_instructions(self, text: str) -> list[InstructionFlag]:
        flags: list[InstructionFlag] = []
        for rule_id, compiled in self._instructions:
            if compiled is None:
                continue
            n = sum(1 for _ in compiled.finditer(text))
            if n:
                flags.append(InstructionFlag(rule_id, "$", n))
        return flags


_GLOBAL_FLAGS = re.compile(r"^\(\?([aiLmsux]+)\)")


def _scoped(regex: str) -> str:
    """Leading global flags `(?i)X` become a scoped group `(?i:X)`, so the pattern can sit inside
    the alternation."""
    match = _GLOBAL_FLAGS.match(regex)
    return f"(?{match.group(1)}:{regex[match.end() :]})" if match else regex


def _compile(regexes: Sequence[str], ids: Sequence[str], kind: str) -> re.Pattern[str] | None:
    if not regexes:
        return None
    scoped = [_scoped(regex) for regex in regexes]
    for regex, item_id in zip(scoped, ids, strict=True):
        try:
            re.compile(regex)
        except re.error:
            raise ValueError(f"{kind} {item_id} does not compile") from None
    return re.compile("|".join(f"(?P<g{i}>{regex})" for i, regex in enumerate(scoped)))
