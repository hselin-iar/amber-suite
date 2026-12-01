"""Independent citation check (DOC2 §2.9, DOC1 differentiator A).

Re-extracts the cited page from the case's original document with a different library (pypdf;
the runtime uses pdfplumber/pypdfium2) and checks that each evidence quote occurs on that page.
It imports nothing from `amber.core.verifier`, `amber.core.evidence` or `amber.core.ingest`
(an import-linter contract enforces it), so a bug in the runtime verifier cannot hide here.
"""

from __future__ import annotations

import io
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from amber.core.contract.evidence import Evidence

__all__ = ["CitationCheck", "check_citations", "page_text"]

_WS = re.compile(r"\s+")


def _norm(text: str) -> str:
    return _WS.sub(" ", unicodedata.normalize("NFKC", text)).strip().casefold()


def page_text(content: bytes, media_type: str, page: int) -> str | None:
    """Text of 1-based `page`, or None when the page does not exist."""
    if media_type.startswith("text/"):
        pages = content.decode("utf-8").split("\f")
        return pages[page - 1] if 1 <= page <= len(pages) else None
    if media_type == "application/pdf":
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(content))
        if not 1 <= page <= len(reader.pages):
            return None
        return reader.pages[page - 1].extract_text() or ""
    raise ValueError(f"reextract: unsupported media type {media_type}")


@dataclass(frozen=True)
class CitationCheck:
    evidence_id: str
    supported: bool
    reason: str


def check_citations(
    evidence: Sequence[Evidence], documents: Mapping[str, tuple[bytes, str]]
) -> list[CitationCheck]:
    """`documents`: document_id -> (bytes, media_type). Evidence without a document or a quote
    (registry, computed rows) is out of scope and not returned."""
    out: list[CitationCheck] = []
    for ev in sorted(evidence, key=lambda e: e.evidence_id):
        if ev.document_id is None or ev.locator is None:
            continue
        doc = documents.get(ev.document_id)
        if doc is None:
            out.append(CitationCheck(ev.evidence_id, False, "document not in case"))
            continue
        if not ev.quote:
            out.append(CitationCheck(ev.evidence_id, False, "empty quote"))
            continue
        text = page_text(doc[0], doc[1], ev.locator.page)
        if text is None:
            out.append(CitationCheck(ev.evidence_id, False, "page out of range"))
        elif _norm(ev.quote) in _norm(text):
            out.append(CitationCheck(ev.evidence_id, True, "quote found"))
        else:
            out.append(CitationCheck(ev.evidence_id, False, "quote not on page"))
    return out
