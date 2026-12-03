"""OutputScanner: PD-7 secret patterns, PD-11 canaries, the INV-6 long-token rule and the PD-12
instruction flag (DOC3-private_deployment §P.3.2, §P.3.3, §P.8).

A hit carries an id, a location and a count, never the matched text, a canary value or any
slice of the input; that holds for its repr and for every exception raised here. A location is
a path into the scanned object (`$`, `$.field`, `$[2]`); a key that is not a plain identifier is
shown by its position (`$.#3`), because a free-form key can itself be content.
Each secret pattern runs on its own (DOC3 §P.8 estimates with one alternation, but an alternation
breaks numbered backreferences and undercounts overlapping hits); canaries are plain substrings
grouped by length.
PD-12 only flags; nothing here blocks.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

from pydantic import BaseModel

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
    """(location, text) for every string in a str / bytes / pydantic model / JSON-like dict or
    list, keys included. Bytes are decoded as UTF-8 (invalid bytes replaced); any other type is
    refused rather than skipped, so nothing escapes the scan."""
    if isinstance(obj, str):
        yield path, obj
    elif isinstance(obj, (bytes, bytearray)):
        yield path, bytes(obj).decode("utf-8", errors="replace")
    elif isinstance(obj, BaseModel):
        yield from walk_strings(obj.model_dump(mode="json"), path)
    elif isinstance(obj, Mapping):
        for i, (key, value) in enumerate(cast("Mapping[Any, Any]", obj).items()):
            name = str(key)
            child = f"{path}.{name}" if _PLAIN_KEY.match(name) else f"{path}.#{i}"
            yield child, name
            yield from walk_strings(value, child)
    elif isinstance(obj, (list, tuple)):
        for i, value in enumerate(cast("Sequence[Any]", obj)):
            yield from walk_strings(value, f"{path}[{i}]")
    elif obj is not None and not isinstance(obj, (bool, int, float)):
        raise TypeError(f"cannot scan a {type(obj).__name__} at {path}")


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
        self._secrets = _compile_each(
            [p.regex for p in patterns.patterns],
            [p.pattern_id for p in patterns.patterns],
            "secret pattern",
        )
        self._canary_set_id = canaries.canary_set_id
        by_length: dict[int, list[Canary]] = {}
        for canary in canaries.canaries:
            by_length.setdefault(len(canary.value), []).append(canary)
        self._canaries = sorted(by_length.items())
        self._long_token = re.compile(rf"\S{{{token_length + 1},}}")
        self._instructions = _compile_each(
            instruction_patterns,
            [f"PD-12:{i}" for i in range(len(instruction_patterns))],
            "instruction pattern",
        )

    def scan_secrets(self, obj: Any) -> list[SecretHit]:
        counts: Counter[tuple[str, str]] = Counter()
        for location, text in walk_strings(obj):
            for pattern_id, compiled in self._secrets:
                n = sum(1 for _ in compiled.finditer(text))
                if n:
                    counts[(pattern_id, location)] += n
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
            n = sum(1 for _ in compiled.finditer(text))
            if n:
                flags.append(InstructionFlag(rule_id, "$", n))
        return flags


def _compile_each(
    regexes: Sequence[str], ids: Sequence[str], kind: str
) -> list[tuple[str, re.Pattern[str]]]:
    """Each pattern compiled on its own: inline flags and numbered backreferences keep their
    meaning, and every pattern counts its own hits. The error names the id, never the regex."""
    compiled: list[tuple[str, re.Pattern[str]]] = []
    for regex, item_id in zip(regexes, ids, strict=True):
        try:
            compiled.append((item_id, re.compile(regex)))
        except re.error:
            raise ValueError(f"{kind} {item_id} does not compile") from None
    return compiled
