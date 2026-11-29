"""Render public search terms and reject private or brand-only queries."""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from hashlib import sha256

_PRIVATE = re.compile(
    r"\b(?:SYN|PRJ|PKG)-[\w-]+|[$€£]|\b\d[\d,.]*\s*USD\b"
    r"|[\w.+-]+@[\w.-]+\.[a-z]{2,}|\+?\d[\d .()-]{7,}\d",
    re.I,
)


@dataclass(frozen=True)
class RenderedQuery:
    text: str
    text_hash: str
    fields_used: tuple[str, ...]


def render(
    class_term: str,
    features: Iterable[str],
    *,
    makers: Iterable[str] = (),
    models: Iterable[str] = (),
    denied_terms: Iterable[str] = (),
) -> RenderedQuery:
    feature_text = " ".join(features).strip()
    if not class_term.strip() or not feature_text:
        raise ValueError("A product query requires class and feature terms")
    fields = {
        "class_term": class_term,
        "features": feature_text,
        "makers": " ".join(makers),
        "models": " ".join(models),
    }
    text = " ".join(item for item in fields.values() if item) + " datasheet"
    lowered = text.casefold()
    if _PRIVATE.search(text) or any(term.casefold() in lowered for term in denied_terms if term):
        raise ValueError("Product query contains a denied term")
    return RenderedQuery(
        text,
        sha256(text.encode()).hexdigest(),
        tuple(key for key, value in fields.items() if value),
    )
