"""RC-5: a computed `blocking` severity sends the envelope to a human (§P.3.4) — pure. The pause
itself is coordinator-side."""

from __future__ import annotations

from collections.abc import Iterable

from amber.core.contract.base import Severity

__all__ = ["requires_human"]


def requires_human(severities: Iterable[Severity]) -> bool:
    return any(s == "blocking" for s in severities)
