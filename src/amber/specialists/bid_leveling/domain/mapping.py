"""Deterministic fuzzy baseline-line mapping and BL-11 synonym sweep planner."""

from __future__ import annotations

import re
from collections.abc import Sequence

from rapidfuzz import fuzz

from amber.specialists.bid_leveling.config import BlConfig

__all__ = ["fuzzy_map_line", "sweep_documents_for_line"]


def fuzzy_map_line(baseline_text: str, bid_line_text: str) -> float:
    """Score similarity in [0, 1] using rapidfuzz.fuzz.token_set_ratio."""
    return round(float(fuzz.token_set_ratio(baseline_text, bid_line_text)) / 100.0, 4)


def sweep_documents_for_line(
    taxonomy_family: str | None,
    bid_texts: Sequence[str],
    cfg: BlConfig,
) -> list[dict[str, str]]:
    """Run BL-11 configured synonym sweep across a single bidder's document texts."""
    if taxonomy_family is None or taxonomy_family not in cfg.synonyms:
        return []
    phrases = cfg.synonyms[taxonomy_family].phrases
    if not phrases:
        return []
    pat = re.compile("|".join(re.escape(p) for p in phrases), re.IGNORECASE)
    hits: list[dict[str, str]] = []
    for idx, text in enumerate(bid_texts):
        for match in pat.finditer(text):
            hits.append(
                {
                    "doc_index": str(idx),
                    "taxonomy_family": taxonomy_family,
                    "matched_phrase": match.group(0),
                }
            )
    return hits
