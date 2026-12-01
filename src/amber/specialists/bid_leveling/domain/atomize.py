"""Deterministic clause atomization into single-obligation ClauseRec items (DOC3 §P.3.2)."""

from __future__ import annotations

import hashlib
import re

from amber.specialists.bid_leveling.ids import ATOMIZER_VERSION, clause_id
from amber.specialists.bid_leveling.models import ClauseRec

__all__ = ["atomize_clauses"]

_SPLIT_RE = re.compile(r"(?:\r?\n+|\s*;\s*|\s+\(\d+\)\s+)")
_BULLET_PREFIX_RE = re.compile(r"^(?:[-*•]+|\(\d+\)|\d+[.)])\s+")


def atomize_clauses(
    page_text: str,
    *,
    document_id: str,
    document_lineage_id: str,
    page: int,
    version: str = ATOMIZER_VERSION,
) -> list[ClauseRec]:
    """Split raw bid text into deterministic atomic clauses with stable IDs."""
    chunks = [
        _BULLET_PREFIX_RE.sub("", part.strip()).strip() for part in _SPLIT_RE.split(page_text)
    ]
    out: list[ClauseRec] = []
    idx = 0
    for chunk in chunks:
        if not chunk:
            continue
        idx += 1
        text_hash = hashlib.sha256(chunk.encode("utf-8")).hexdigest()
        locator = {"page": page, "clause_index": idx}
        cid = clause_id(document_lineage_id, locator, text_hash)
        out.append(
            ClauseRec(
                clause_id=cid,
                document_id=document_id,
                locator=locator,
                text_hash=text_hash,
                atomizer_version=version,
                text=chunk,
            )
        )
    return out
