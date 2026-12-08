"""Locator helpers (DOC3-overall §3.3): bbox union, token selection, char-span <-> token mapping.

`resolve` is the single place that turns a locked `Locator` (L-4) into the canonical text under
it, for `cite()` and for verifier V2. It reads stored tokens and cells only: it can return less
text than asked for, never text that is not on the page.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Literal

from amber.core.contract.evidence import Locator
from amber.core.ingest.models import BBox, Cell, PageData, TableData, Token

__all__ = [
    "LocatorError",
    "Resolved",
    "bbox_union",
    "find_quote",
    "resolve",
    "span_to_tokens",
    "token_in_bbox",
    "tokens_to_span",
]

BBOX_SLACK = 0.5
"""Points of slack when testing a token centre against a locator bbox: absorbs float rounding in
stored boxes; far below any glyph size, so it cannot pull in a neighbouring word."""


class LocatorError(ValueError):
    """The locator does not resolve on this page (V1 fails with this message)."""


@dataclass(frozen=True)
class Resolved:
    text: str
    """Canonical text under the locator, from stored tokens/cells, in reading order."""
    tokens: tuple[Token, ...] = ()
    cells: tuple[Cell, ...] = ()
    kind: Literal["text", "table"] = "text"
    header: str | None = None
    """Column header text for a single table cell (the document's own unit source)."""

    @property
    def data_class(self) -> Literal["price"] | None:
        """`price` when any token or cell under the locator is price-tagged (fails closed)."""
        if any(t.data_class == "price" for t in self.tokens) or any(
            c.data_class == "price" for c in self.cells
        ):
            return "price"
        return None


def bbox_union(boxes: Iterable[BBox]) -> BBox:
    bs = list(boxes)
    if not bs:
        raise ValueError("bbox_union of no boxes")
    return (
        min(b[0] for b in bs),
        min(b[1] for b in bs),
        max(b[2] for b in bs),
        max(b[3] for b in bs),
    )


def token_in_bbox(token: Token, bbox: BBox) -> bool:
    """A token belongs to a region when its centre lies inside it (with BBOX_SLACK)."""
    if token.bbox is None:
        return False
    cx = (token.bbox[0] + token.bbox[2]) / 2
    cy = (token.bbox[1] + token.bbox[3]) / 2
    return (
        bbox[0] - BBOX_SLACK <= cx <= bbox[2] + BBOX_SLACK
        and bbox[1] - BBOX_SLACK <= cy <= bbox[3] + BBOX_SLACK
    )


def span_to_tokens(tokens: Sequence[Token], span: tuple[int, int]) -> tuple[Token, ...]:
    """Tokens whose char_span overlaps [start, end)."""
    start, end = span
    return tuple(
        t
        for t in tokens
        if t.char_span is not None and t.char_span[0] < end and t.char_span[1] > start
    )


def tokens_to_span(tokens: Sequence[Token]) -> tuple[int, int]:
    spans = [t.char_span for t in tokens if t.char_span is not None]
    if not spans:
        raise ValueError("tokens carry no char_span")
    return min(s[0] for s in spans), max(s[1] for s in spans)


def _within_page(bbox: BBox, page: PageData) -> bool:
    return (
        bbox[0] >= -BBOX_SLACK
        and bbox[1] >= -BBOX_SLACK
        and bbox[2] <= page.width + BBOX_SLACK
        and bbox[3] <= page.height + BBOX_SLACK
        and bbox[0] <= bbox[2]
        and bbox[1] <= bbox[3]
    )


def _resolve_table(table: TableData, loc: Locator) -> Resolved:
    pages = table.page_span or (table.page_no,)
    if loc.page != table.page_no and loc.page not in pages:
        raise LocatorError(
            f"table {table.table_id!r} is on page {table.page_no}, not page {loc.page}"
        )
    if loc.row is None:
        raise LocatorError(f"table locator {table.table_id!r} needs a row")
    if not 1 <= loc.row <= len(table.rows):
        raise LocatorError(
            f"row {loc.row} out of range 1..{len(table.rows)} in table {table.table_id!r}"
        )
    row = table.rows[loc.row - 1]
    if loc.col is None:
        cells = row
    else:
        if not 1 <= loc.col <= len(row):
            raise LocatorError(
                f"col {loc.col} out of range 1..{len(row)} in table {table.table_id!r} "
                f"row {loc.row}"
            )
        cells = (row[loc.col - 1],)
    if loc.bbox is not None:
        for cell in cells:
            if cell.bbox is None or not token_in_bbox(Token(0, cell.text, cell.bbox), loc.bbox):
                raise LocatorError(
                    f"bbox {loc.bbox} does not hold row {loc.row} of table {table.table_id!r}"
                )
    header = None
    if loc.col is not None and len(table.header) >= loc.col:
        header = table.header[loc.col - 1].text
    return Resolved(
        text=" ".join(c.text for c in cells), cells=tuple(cells), kind="table", header=header
    )


def resolve(page: PageData, loc: Locator, tables: Sequence[TableData] = ()) -> Resolved:
    """Canonical text under `loc` on `page`. Raises LocatorError when it does not resolve.

    Order of precedence: `table_id` (cell or row), then `char_span` (exact slice of page text),
    then `bbox` (tokens whose centre lies inside, in reading order). `tables` are the document's
    stitched tables; a table is found there first, then among the page's own tables.
    """
    if loc.page != page.page_no:
        raise LocatorError(f"locator page {loc.page} is not page {page.page_no}")
    if loc.table_id is not None:
        for table in (*tables, *page.tables):
            if table.table_id == loc.table_id:
                return _resolve_table(table, loc)
        raise LocatorError(f"no table {loc.table_id!r} on page {loc.page}")
    if loc.char_span is not None:
        start, end = loc.char_span
        if not 0 <= start < end <= len(page.text):
            raise LocatorError(
                f"char_span {loc.char_span} outside page text (0..{len(page.text)}) "
                f"on page {loc.page}"
            )
        toks = span_to_tokens(page.tokens, loc.char_span)
        spanned = [t.char_span for t in page.tokens if t.char_span is not None]
        if spanned and (
            start not in {sp[0] for sp in spanned} or end not in {sp[1] for sp in spanned}
        ):
            raise LocatorError(
                f"char_span {loc.char_span} does not start and end on token boundaries "
                f"on page {loc.page}"
            )
        if loc.bbox is not None and not all(token_in_bbox(t, loc.bbox) for t in toks):
            raise LocatorError(f"char_span {loc.char_span} and bbox disagree on page {loc.page}")
        return Resolved(text=page.text[start:end], tokens=toks)
    if loc.bbox is not None:
        if not _within_page(loc.bbox, page):
            raise LocatorError(
                f"bbox {loc.bbox} outside page {loc.page} ({page.width}x{page.height} pt)"
            )
        toks = tuple(t for t in page.tokens if token_in_bbox(t, loc.bbox))
        if not toks:
            raise LocatorError(f"no text under bbox {loc.bbox} on page {loc.page}")
        return Resolved(text=" ".join(t.text for t in toks), tokens=toks)
    raise LocatorError("locator names no table, char_span or bbox")


_DASHES = dict.fromkeys(map(ord, "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"), "-")


def _fold(text: str) -> tuple[str, list[int]]:
    """`text` reduced to what a quote must share with a page, with the offset each kept character
    came from: no spacing, brackets, dot leaders or thousands commas; one kind of dash."""
    out: list[str] = []
    at: list[int] = []
    for i, raw in enumerate(text):
        before, after = text[i - 1 : i], text[i + 1 : i + 2]
        for char in unicodedata.normalize("NFKC", raw).casefold().translate(_DASHES):
            if char == ".":
                keep = after.isdigit() and before not in (".", "\u2026")  # a decimal point
            elif char == "-":
                keep = not (before.isalpha() and after.isalpha())  # "Lead-time"
            else:
                keep = char.isalnum() or char in "%+/$&#<>=\u00b1\u00b0"
            if keep:
                out.append(char)
                at.append(i)
    return "".join(out), at


def _joins(text: str, i: int, step: int) -> bool:
    """Whether the character at `i` continues the word or number next to it."""
    char = text[i : i + 1] if i >= 0 else ""
    beyond = text[i + step : i + step + 1] if i + step >= 0 else ""
    return char.isalnum() or (char in (".", ",") and beyond.isdigit())


def find_quote(text: str, quote: str) -> tuple[int, int] | None:
    """The span of `text` that says `quote`, however each was spaced or punctuated. Whole words and
    numbers only: "500 kW" is not inside "2500 kW" or "1,500 kW"."""
    haystack, at = _fold(text)
    needle, _ = _fold(quote)
    start = haystack.find(needle) if needle else -1
    while start >= 0:
        first, last = at[start], at[start + len(needle) - 1]
        if not _joins(text, first - 1, -1) and not _joins(text, last + 1, 1):
            return first, last + 1
        start = haystack.find(needle, start + 1)
    return None
