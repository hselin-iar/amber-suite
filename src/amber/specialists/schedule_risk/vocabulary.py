"""Schedule risk output vocabulary, forbidden-term scanner, and statement templates (SR-19)."""

from __future__ import annotations

import re

__all__ = ["FORBIDDEN_TERMS", "SUMMARY_TEMPLATES", "check_forbidden"]

FORBIDDEN_TERMS: tuple[str, ...] = (
    "approved",
    "guaranteed",
    "entitled",
    "responsible for the delay",
    "caused by",
    "time extension owed",
    "non-compliant schedule",
    "compliant schedule",
    "fails DCMA",
)

_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (term, re.compile(rf"\b{re.escape(term)}\b", re.IGNORECASE)) for term in FORBIDDEN_TERMS
)

SUMMARY_TEMPLATES: dict[str, str] = {
    "usable": "Schedule health checks completed with usable logic.",
    "restricted": (
        "Schedule health checks flagged structural issues; item classes held as cannot_determine."
    ),
    "unusable": "Schedule logic cycles detected; CPM dates withheld pending schedule revision.",
    "no_schedule": "No schedule document registered; delivery risk requires schedule input.",
}


def check_forbidden(text: str) -> list[str]:
    """Return all SR-19 forbidden terms found in `text`."""
    return [term for term, pattern in _PATTERNS if pattern.search(text)]
