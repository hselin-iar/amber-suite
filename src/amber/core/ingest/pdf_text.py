"""Text route (DOC3-overall §3.3): pdfplumber words with boxes, ruled tables, reading order.

Coordinates are pdfplumber's: PDF points, origin top-left, rotation already normalised (a page
with /Rotate reports its chars in the displayed frame). Hidden characters (hidden.py) are removed
before words and tables are built. Reading order: lines are grouped by `top`; runs of lines that
share a column gutter (a vertical strip of at least `column_gap_pt` with words on both sides) are
read column by column. A band of at least `borderless_min_cols` columns and
`borderless_min_rows` lines is a borderless-table candidate (`ruled=False`, read row by row).
Text inside a ruled table is read row by row.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pdfplumber
from pdfplumber.page import Page

from amber.core.ingest.config import IngestConfig
from amber.core.ingest.hidden import classify_hidden_chars, hidden_issues, invisible_char_boxes
from amber.core.ingest.models import BBox, Cell, IngestIssue, PageData, TableData, Token
from amber.core.ingest.render import dark_share_reader

__all__ = ["TextLayer", "Word", "build_tokens", "extract_text_layer", "hex_color"]


@dataclass(frozen=True)
class Word:
    text: str
    x0: float
    top: float
    x1: float
    bottom: float
    font: str | None = None
    size: float | None = None
    color: str | None = None


@dataclass(frozen=True)
class TextLayer:
    """The text route's page plus what the hidden-text scan found while building it."""

    page: PageData
    hidden: tuple[IngestIssue, ...]
    has_images: bool


def hex_color(color: object) -> str | None:
    """pdfplumber non-stroking colour (gray, RGB or CMYK tuple) as #rrggbb."""
    if not isinstance(color, tuple):
        return None
    parts: list[float] = []
    for value in color:  # pyright: ignore[reportUnknownVariableType]
        if not isinstance(value, int | float):
            return None
        parts.append(float(value))
    if len(parts) == 1:
        rgb = (parts[0], parts[0], parts[0])
    elif len(parts) == 3:
        rgb = (parts[0], parts[1], parts[2])
    elif len(parts) == 4:
        c, m, y, k = parts
        rgb = ((1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k))
    else:
        return None
    return "#" + "".join(f"{round(min(max(v, 0.0), 1.0) * 255):02x}" for v in rgb)


def _word(raw: Mapping[str, Any]) -> Word:
    size = raw.get("size")
    return Word(
        text=str(raw["text"]),
        x0=float(raw["x0"]),
        top=float(raw["top"]),
        x1=float(raw["x1"]),
        bottom=float(raw["bottom"]),
        font=str(raw["fontname"]) if raw.get("fontname") is not None else None,
        size=float(size) if isinstance(size, int | float) else None,
        color=hex_color(raw.get("non_stroking_color")),
    )


def _union(boxes: Sequence[BBox]) -> BBox:
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def _box(word: Word) -> BBox:
    return (word.x0, word.top, word.x1, word.bottom)


def _inside(word: Word, box: BBox) -> bool:
    cx, cy = (word.x0 + word.x1) / 2, (word.top + word.bottom) / 2
    return box[0] <= cx <= box[2] and box[1] <= cy <= box[3]


def _lines(words: Sequence[Word], tolerance: float) -> list[list[Word]]:
    lines: list[list[Word]] = []
    for word in sorted(words, key=lambda w: (w.top, w.x0)):
        if lines and word.top - lines[-1][0].top <= tolerance:
            lines[-1].append(word)
        else:
            lines.append([word])
    return [sorted(line, key=lambda w: w.x0) for line in lines]


Interval = tuple[float, float]


def _free(line: Sequence[Word], width: float) -> list[Interval]:
    """Horizontal strips of the page this line leaves empty (margins included)."""
    edges = [
        min(0.0, line[0].x0),
        *[v for w in line for v in (w.x0, w.x1)],
        max(width, line[-1].x1),
    ]
    return [(edges[i], edges[i + 1]) for i in range(0, len(edges), 2) if edges[i + 1] > edges[i]]


def _internal_gaps(line: Sequence[Word], gap: float) -> list[Interval]:
    """Gaps of at least `gap` between words sorted by x0 (covered extent tracked)."""
    gaps: list[Interval] = []
    reach = line[0].x1
    for word in line[1:]:
        if word.x0 - reach >= gap:
            gaps.append((reach, word.x0))
        reach = max(reach, word.x1)
    return gaps


def _intersect(a: Sequence[Interval], b: Sequence[Interval], gap: float) -> list[Interval]:
    out: list[Interval] = []
    for a0, a1 in a:
        for b0, b1 in b:
            lo, hi = max(a0, b0), min(a1, b1)
            if hi - lo >= gap:
                out.append((lo, hi))
    return out


def _line_height(line: Sequence[Word]) -> float:
    return max(w.bottom - w.top for w in line)


@dataclass
class _Band:
    members: list[int]
    gutters: list[Interval]


def _bands(
    lines: list[list[Word]], blocked: list[bool], width: float, config: IngestConfig
) -> list[_Band]:
    gap = config.column_gap_pt
    owner: list[int | None] = [None] * len(lines)
    bands: list[_Band] = []

    def close_enough(a: int, b: int) -> bool:
        spacing = abs(lines[b][0].top - lines[a][0].top)
        return spacing <= config.band_max_line_spacing * max(
            _line_height(lines[a]), _line_height(lines[b])
        )

    for start, line in enumerate(lines):
        if blocked[start] or owner[start] is not None:
            continue
        gutters = _internal_gaps(line, gap)
        following = start + 1
        if (
            not gutters
            and following < len(lines)
            and not blocked[following]
            and owner[following] is None
            and close_enough(start, following)
        ):
            # Columns whose baselines differ: the gutter shows only across two lines.
            merged = sorted([*line, *lines[following]], key=lambda w: w.x0)
            gutters = _internal_gaps(merged, gap)
        if not gutters:
            continue
        members = [start]
        for step in (-1, 1):
            j = start + step
            while 0 <= j < len(lines) and not blocked[j] and owner[j] is None:
                if not close_enough(j - step, j):
                    break
                narrowed = _intersect(gutters, _free(lines[j], width), gap)
                if not narrowed:
                    break
                gutters = narrowed
                members.append(j)
                j += step
        members.sort()
        words = [w for i in members for w in lines[i]]
        valid = [
            g
            for g in gutters
            if any(w.x1 <= g[0] for w in words) and any(w.x0 >= g[1] for w in words)
        ]
        if len(members) >= 2 and valid:
            for i in members:
                owner[i] = len(bands)
            bands.append(_Band(members, sorted(valid)))
    return bands


def _split(line: Sequence[Word], gutters: Sequence[Interval]) -> list[list[Word]]:
    columns: list[list[Word]] = [[] for _ in range(len(gutters) + 1)]
    for word in line:
        centre = (word.x0 + word.x1) / 2
        columns[sum(1 for g in gutters if centre >= (g[0] + g[1]) / 2)].append(word)
    return columns


def _reading_order(
    words: Sequence[Word], ruled: Sequence[BBox], width: float, config: IngestConfig
) -> tuple[list[list[Word]], list[tuple[list[list[list[Word]]], BBox]]]:
    """Lines in reading order, plus borderless-table candidates (rows of cells, bbox)."""
    lines = _lines(words, config.line_tolerance_pt)
    blocked = [any(all(_inside(w, box) for w in line) for box in ruled) for line in lines]
    bands = _bands(lines, blocked, width, config)
    first = {band.members[0]: band for band in bands}
    member = {i for band in bands for i in band.members}
    ordered: list[list[Word]] = []
    borderless: list[tuple[list[list[list[Word]]], BBox]] = []
    for i, line in enumerate(lines):
        if i in first:
            band = first[i]
            grid = [_split(lines[m], band.gutters) for m in band.members]
            is_table = (
                len(band.gutters) + 1 >= config.borderless_min_cols
                and len(band.members) >= config.borderless_min_rows
            )
            if is_table:
                ordered.extend(lines[m] for m in band.members)
                box = _union([_box(w) for m in band.members for w in lines[m]])
                borderless.append((grid, box))
            else:
                for col in range(len(band.gutters) + 1):
                    ordered.extend(row[col] for row in grid if row[col])
        elif i not in member:
            ordered.append(line)
    return ordered, borderless


def build_tokens(lines: Sequence[Sequence[Word]]) -> tuple[tuple[Token, ...], str]:
    """Tokens in reading order and the page text they index (spaces within, newlines between)."""
    tokens: list[Token] = []
    parts: list[str] = []
    offset = 0
    for n, line in enumerate(lines):
        if n:
            parts.append("\n")
            offset += 1
        for k, word in enumerate(line):
            if k:
                parts.append(" ")
                offset += 1
            tokens.append(
                Token(
                    idx=len(tokens),
                    text=word.text,
                    bbox=_box(word),
                    font=word.font,
                    size=word.size,
                    color=word.color,
                    char_span=(offset, offset + len(word.text)),
                )
            )
            parts.append(word.text)
            offset += len(word.text)
    return tuple(tokens), "".join(parts)


def _ruled_tables(page: Page, page_no: int) -> list[TableData]:
    tables: list[TableData] = []
    for n, table in enumerate(page.find_tables(), start=1):
        texts = table.extract()
        grid: list[tuple[Cell, ...]] = []
        for row, row_texts in zip(table.rows, texts, strict=True):
            grid.append(
                tuple(
                    Cell(text=text or "", bbox=bbox)
                    for bbox, text in zip(row.cells, row_texts, strict=True)
                )
            )
        if not grid:
            continue
        tables.append(
            TableData(
                table_id=f"T-p{page_no}-{n}",
                page_no=page_no,
                header=grid[0],
                rows=tuple(grid[1:]),
                bbox=table.bbox,
                page_span=(page_no,),
                ruled=True,
            )
        )
    return tables


def _borderless_table(grid: list[list[list[Word]]], box: BBox, page_no: int, n: int) -> TableData:
    rows = tuple(
        tuple(
            Cell(
                text=" ".join(w.text for w in cell),
                bbox=_union([_box(w) for w in cell]) if cell else None,
            )
            for cell in row
        )
        for row in grid
    )
    return TableData(
        table_id=f"T-p{page_no}-{n}",
        page_no=page_no,
        header=rows[0],
        rows=rows[1:],
        bbox=box,
        page_span=(page_no,),
        ruled=False,
    )


def extract_text_layer(
    path: Path, document_id: str, page_no: int, config: IngestConfig
) -> TextLayer:
    invisible = invisible_char_boxes(path, page_no)
    with pdfplumber.open(path) as pdf:
        page = pdf.pages[page_no - 1]
        images: list[BBox] = [
            (float(i["x0"]), float(i["top"]), float(i["x1"]), float(i["bottom"]))
            for i in page.images
        ]
        chars = list(page.chars)
        raw_words = page.extract_words(return_chars=True, expand_ligatures=False)
        reasons = classify_hidden_chars(
            chars,
            [w["chars"] for w in raw_words],
            page.bbox,
            invisible,
            images,
            config,
            dark_share=dark_share_reader(path, page_no, page.cropbox),
        )
        hidden = {key for key in reasons}
        visible = page.filter(lambda obj: obj.get("object_type") != "char" or id(obj) not in hidden)
        words = [
            _word(w)
            for w in visible.extract_words(
                keep_blank_chars=False,
                expand_ligatures=False,
                extra_attrs=["fontname", "size", "non_stroking_color"],
            )
        ]
        ruled = _ruled_tables(visible, page_no)
        ordered, borderless = _reading_order(
            words, [t.bbox for t in ruled if t.bbox is not None], float(page.width), config
        )
        tables = ruled + [
            _borderless_table(grid, box, page_no, len(ruled) + n)
            for n, (grid, box) in enumerate(borderless, start=1)
        ]
        tokens, text = build_tokens(ordered)
        issues = hidden_issues(document_id, page_no, chars, reasons, config.line_tolerance_pt)
        result = PageData(
            document_id=document_id,
            page_no=page_no,
            width=float(page.width),
            height=float(page.height),
            rotation=int(page.rotation),
            route="text",
            tokens=tokens,
            tables=tuple(tables),
            text_layer_chars=sum(1 for ch in text if not ch.isspace()),
            text=text,
        )
        return TextLayer(page=result, hidden=issues, has_images=bool(images))
