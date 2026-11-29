"""Render outbound searches from public, allowlisted fields."""

import re
from collections.abc import Mapping

_MONEY = re.compile(r"[$€£¥]|\b[0-9][0-9,.]*\s*(?:USD|dollars?|euros?|pounds?)\b", re.I)
_CONTACT = re.compile(
    r"[\w.+-]+@[\w.-]+\.[a-z]{2,}|\+?\d[\d .()-]{7,}\d"
    r"|\b\d+\s+(?:[\w-]+\s+){1,4}(?:st(?:reet)?|ave(?:nue)?|rd|road|blvd|drive|lane)\b",
    re.I,
)


def scope_summary_ok(
    text: str, project_terms: frozenset[str], bidder_terms: frozenset[str]
) -> bool:
    if _MONEY.search(text):
        return False
    folded = " ".join(text.casefold().split())
    return not any(
        re.search(r"(?<!\w)" + re.escape(" ".join(term.casefold().split())) + r"(?!\w)", folded)
        for term in project_terms | bidder_terms
        if term.strip()
    )


def redact_for_search(text: str) -> str:
    return " ".join(_CONTACT.sub(" ", text).split())


def build_query(seeds: Mapping[str, str], allow: frozenset[str]) -> str:
    for field, value in seeds.items():
        if field not in allow or not scope_summary_ok(value, frozenset(), frozenset()):
            raise ValueError(f"Rejected query field: {field}")
    query = " ".join(filter(None, (redact_for_search(value) for value in seeds.values())))
    if not query:
        raise ValueError("Empty public query")
    return query
