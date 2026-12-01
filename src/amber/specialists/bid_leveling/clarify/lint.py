"""CG-2 cross-bidder/ranking/commitment linter, CG-3 flag, and form-parity check (BL-17)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from rapidfuzz import fuzz

from amber.specialists.bid_leveling.config import BlConfig

__all__ = ["Cg2Result", "check_cg2", "check_cg3", "check_form_parity"]

_CG3_PATTERNS = re.compile(
    r"\b(?:alternate maker|substitute|propose an alternate|"
    r"alternative solution|redesign|lower cost by)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Cg2Result:
    passed: bool
    reasons: tuple[str, ...] = ()


def check_cg2(
    question_text: str,
    *,
    bidder_id: str,
    other_bidder_names: Sequence[str],
    other_bidder_identifiers: Sequence[str],
    other_bidder_amounts: Sequence[str],
    cfg: BlConfig,
) -> Cg2Result:
    """Block other-bidder leaks, ranking/commitment words, or >60 words."""
    del bidder_id
    reasons: list[str] = []
    lowered = question_text.casefold()
    words = [w for w in re.split(r"\s+", question_text.strip()) if w]
    if len(words) > 60:
        reasons.append("exceeds_60_words")

    for name in other_bidder_names:
        if not name.strip():
            continue
        if (
            name.casefold() in lowered
            or fuzz.partial_ratio(name.casefold(), lowered) >= cfg.cg2_name_partial_ratio
        ):
            reasons.append("other_bidder_name_leak")
            break

    for ident in other_bidder_identifiers:
        if ident.strip() and ident.casefold() in lowered:
            reasons.append("other_bidder_identifier_leak")
            break

    for amt in other_bidder_amounts:
        if amt.strip() and amt.casefold() in lowered:
            reasons.append("other_bidder_amount_leak")
            break

    tokens = set(re.findall(r"[a-z]+", lowered))
    for w in cfg.cg2_ranking_words:
        if w.casefold() in tokens:
            reasons.append(f"ranking_word:{w}")
            break
    for w in cfg.cg2_forbidden_commitment_words:
        if w.casefold() in tokens:
            reasons.append(f"forbidden_word:{w}")
            break

    return Cg2Result(passed=len(reasons) == 0, reasons=tuple(reasons))


def check_cg3(question_text: str) -> bool:
    """Flag suggestive solution-proposing questions for human review (CG-3)."""
    return bool(_CG3_PATTERNS.search(question_text))


def check_form_parity(question_a: str, question_b: str) -> bool:
    """Verify two drafts for the same issue kind share neutral sentence skeleton and <=60 words."""
    a_prefix = question_a.strip().split()[:4]
    b_prefix = question_b.strip().split()[:4]
    a_len = len(question_a.split())
    b_len = len(question_b.split())
    return a_prefix == b_prefix and a_len <= 60 and b_len <= 60
