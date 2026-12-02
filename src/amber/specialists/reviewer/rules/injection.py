"""RC-12: instruction-like text in a span or memo line is quoted, never followed (§P.3.4) — pure."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass

from amber.specialists.reviewer.config import InjectionPattern

__all__ = ["InjectionHit", "scan"]


@dataclass(frozen=True)
class InjectionHit:
    pattern_id: str
    targets_reviewer: bool
    quote: str
    quote_sha256: str


def scan(
    text: str,
    patterns: Sequence[InjectionPattern],
    *,
    context_chars: int,
    quote_chars: int,
) -> list[InjectionHit]:
    """`context_chars` / `quote_chars`: rule pack `injection.context_chars` / `.quote_chars`."""
    hits: list[InjectionHit] = []
    for p in patterns:
        m = re.search(p.regex, text, flags=re.IGNORECASE)
        if m is None:
            continue
        start = max(0, m.start() - context_chars)
        quote = text[start : start + quote_chars]
        hits.append(
            InjectionHit(
                p.id, p.targets_reviewer, quote, hashlib.sha256(quote.encode()).hexdigest()
            )
        )
    return hits
