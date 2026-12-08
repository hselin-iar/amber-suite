"""Spans and datamarking (DOC3-RC §P.3.2 `spans.py`, §P.4) — pure.

`build_spans` keeps only verified document evidence of a target (never computed evidence, never
an unversioned document); `shuffle_spans` gives trial 2 a deterministic order per seed;
`datamark` wraps text in `<<SPAN …>>…<</SPAN>>` blocks (data, never instructions). A closing
delimiter found inside the text is escaped so a quote cannot end its own block.

Private profile (§P.3.5 pre_core step 7): `span_budget` is the span budget per trial,
`min(cap, max_context - prompt_estimate)`; `trim_spans` / `trim_text` cut what the model sees to it.
Tokens are estimated as characters / 4 (`CHARS_PER_TOKEN`, a heuristic: no tokenizer is loaded).
"""

from __future__ import annotations

import hashlib
import random
from collections.abc import Iterable, Sequence
from typing import Literal

from amber.specialists.reviewer.models import EvidenceView, Span, TargetView

__all__ = [
    "CHARS_PER_TOKEN",
    "build_spans",
    "cited_pages",
    "datamark",
    "datamark_claim",
    "datamark_memo",
    "escape",
    "shuffle_spans",
    "span_budget",
    "trim_spans",
    "trim_text",
]

CHARS_PER_TOKEN = 4
"""Token estimate for the private span budget (heuristic, not a tokenizer)."""

# Evidence side -> whose document it is, in words the model can read.
_SOURCE = {
    "baseline": "the specification",
    "requirement": "the specification",
    "bid": "the bidder's own submission",
    "quote": "the supplier's own quote",
    "claim": "the supplier's own document",
    "owner_estimate": "the owner's estimate",
    "web": "a web page",
}

_LEFT, _RIGHT = "\u2039\u2039", "\u203a\u203a"
_DELIMS = ("<</SPAN>>", "<</CLAIM>>", "<</MEMO>>", "<<SPAN", "<<CLAIM", "<<MEMO")


def escape(text: str) -> str:
    """Neutralise block delimiters inside data: `<<`/`>>` around a delimiter become U+2039 /
    U+203A pairs, so a quote can never open or close a block."""
    out = text
    for d in _DELIMS:
        if d in out:
            out = out.replace(d, d.replace("<<", _LEFT).replace(">>", _RIGHT))
    return out


def _usable(e: EvidenceView) -> bool:
    return (
        e.verified
        and e.tier != "computed"
        and e.side != "computed"
        and e.document_id is not None
        and bool(e.document_version_hash)
        and e.locator is not None
        and bool(e.quote)
    )


def build_spans(
    t: TargetView, *, side: Literal["left", "right", "single"] = "single"
) -> list[Span]:
    """Spans from the target's verified document evidence, in citation order."""
    spans: list[Span] = []
    for e in t.evidence:
        if not _usable(e):
            continue
        assert e.document_id is not None
        assert e.locator is not None
        assert e.document_version_hash
        spans.append(
            Span(
                evidence_id=e.evidence_id,
                document_id=e.document_id,
                document_version_hash=e.document_version_hash,
                page=e.locator.page,
                bbox=e.locator.bbox,
                table_id=e.locator.table_id,
                quote=e.quote,
                source=_SOURCE.get(e.side, ""),
                finding_id=t.finding_id,
                side=side,
            )
        )
    return spans


def cited_pages(spans: Iterable[Span]) -> dict[str, set[int]]:
    """document_id -> cited pages."""
    pages: dict[str, set[int]] = {}
    for s in spans:
        pages.setdefault(s.document_id, set()).add(s.page)
    return pages


def shuffle_spans(spans: Sequence[Span], seed: str) -> list[Span]:
    """A permutation of `spans`, the same for the same seed (trial 2, RC-17)."""
    rng = random.Random(int(hashlib.sha256(seed.encode()).hexdigest()[:16], 16))
    out = list(spans)
    rng.shuffle(out)
    return out


def datamark(span: Span) -> str:
    table = f" table={span.table_id}" if span.table_id else ""
    side = f" side={span.side}" if span.side != "single" else ""
    source = f' from="{span.source}"' if span.source else ""
    head = f"id={span.evidence_id} doc={span.document_id} page={span.page}{table}{side}{source}"
    return f"<<SPAN {head}>>{escape(span.quote)}<</SPAN>>"


def datamark_claim(t: TargetView, *, side: Literal["left", "right", "single"] = "single") -> str:
    """The claim: statement and typed values (no producer rationale, no other scope's payload)."""
    values = "; ".join(f"{v.field}={v.value}" + (f" {v.unit}" if v.unit else "") for v in t.values)
    body = t.statement + (f" [values: {values}]" if values else "")
    tag = f" side={side}" if side != "single" else ""
    return f"<<CLAIM id={t.finding_id} type={t.type}{tag}>>{escape(body)}<</CLAIM>>"


def datamark_memo(memo_line_id: str, text: str) -> str:
    return f"<<MEMO id={memo_line_id}>>{escape(text)}<</MEMO>>"


def span_budget(*, cap: int, max_context: int | None, prompt_chars: int) -> int:
    """Span tokens per trial: `min(cap, max_context - prompt_estimate)`, the prompt estimated as
    `prompt_chars / CHARS_PER_TOKEN`; no `max_context` (not configured) -> `cap`; never below 0."""
    if max_context is None:
        return max(0, cap)
    return max(0, min(cap, max_context - prompt_chars // CHARS_PER_TOKEN))


def trim_spans(spans: Sequence[Span], budget_tokens: int) -> list[Span]:
    """The spans, in the order given, whose quotes fit `budget_tokens`; the first that does not
    fit keeps the prefix of its quote that does, and later spans are dropped (deterministic)."""
    left = budget_tokens * CHARS_PER_TOKEN
    out: list[Span] = []
    for span in spans:
        if left <= 0:
            break
        if len(span.quote) <= left:
            out.append(span)
            left -= len(span.quote)
            continue
        out.append(span.model_copy(update={"quote": span.quote[:left]}))
        left = 0
    return out


def trim_text(text: str, budget_tokens: int) -> str:
    """The prefix of `text` that fits `budget_tokens`."""
    return text[: max(0, budget_tokens) * CHARS_PER_TOKEN]
