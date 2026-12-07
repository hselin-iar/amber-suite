"""Hidden-text detector (DOC3-overall §3.3): reported as `hidden_text_present`, never followed.

A character is hidden when it is drawn invisibly (text render mode 3), in white with nothing but
white behind it, below the tiny-font size, or outside the page box (a word wholly outside is
`off_page`, a word crossing the edge is `clipped`). Hidden characters are removed from the
page's tokens, text and tables, so `cite` can never quote them; each run of hidden characters on
one line becomes one located issue. The issue detail never repeats the hidden text (it may be a
prompt injection).

Invisible text over an image is the OCR text layer of a searchable scan, not an attack: it is
dropped from the tokens (the page then routes to OCR) but not reported.
"""

from __future__ import annotations

import ctypes
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, cast

import pypdfium2 as pdfium  # pyright: ignore[reportMissingTypeStubs]
import pypdfium2.raw as pdfium_c  # pyright: ignore[reportMissingTypeStubs]

from amber.core.ingest.config import IngestConfig
from amber.core.ingest.models import BBox, IngestIssue

__all__ = [
    "HiddenReason",
    "classify_hidden_chars",
    "hidden_issues",
    "invisible_char_boxes",
    "to_displayed",
]

HiddenReason = Literal["white_text", "tiny_text", "off_page", "clipped", "invisible_render_mode"]
Char = Mapping[str, Any]
# White text covers well under 70% of its own box, so a fill behind it shows at least this much.
_FILL_SHARE = 0.3


def to_displayed(
    box: tuple[float, float, float, float],
    mediabox: tuple[float, float, float, float],
    rotation: int,
) -> BBox:
    """(left, bottom, right, top) in PDF user space -> (x0, top, x1, bottom) in the displayed,
    rotation-normalised frame (origin top-left), the frame pdfplumber reports."""
    mx0, my0, mx1, my1 = mediabox
    width, height = mx1 - mx0, my1 - my0
    left, bottom, right, top = box
    points = [(x - mx0, height - (y - my0)) for x in (left, right) for y in (bottom, top)]
    turn = rotation % 360
    if turn == 90:
        points = [(height - v, u) for u, v in points]
    elif turn == 180:
        points = [(width - u, height - v) for u, v in points]
    elif turn == 270:
        points = [(v, width - u) for u, v in points]
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return (min(xs), min(ys), max(xs), max(ys))


def invisible_char_boxes(path: Path, page_no: int) -> tuple[BBox, ...]:
    """Loose boxes (displayed frame) of characters drawn with text render mode 3."""
    document = pdfium.PdfDocument(path)
    try:
        page: Any = document[page_no - 1]
        mediabox = cast("tuple[float, float, float, float]", tuple(page.get_mediabox()))
        rotation = int(page.get_rotation())
        textpage = pdfium_c.FPDFText_LoadPage(page.raw)
        boxes: list[BBox] = []
        try:
            rect = pdfium_c.FS_RECTF()
            for index in range(pdfium_c.FPDFText_CountChars(textpage)):
                obj = pdfium_c.FPDFText_GetTextObject(textpage, index)
                if not obj:
                    continue
                mode = pdfium_c.FPDFTextObj_GetTextRenderMode(obj)
                if mode != pdfium_c.FPDF_TEXTRENDERMODE_INVISIBLE:
                    continue
                if not pdfium_c.FPDFText_GetLooseCharBox(textpage, index, ctypes.byref(rect)):
                    continue
                box = (float(rect.left), float(rect.bottom), float(rect.right), float(rect.top))
                boxes.append(to_displayed(box, mediabox, rotation))
        finally:
            pdfium_c.FPDFText_ClosePage(textpage)
        return tuple(boxes)
    finally:
        document.close()


def _centre_in(char: Char, boxes: Iterable[BBox], slack: float = 0.5) -> bool:
    cx = (float(char["x0"]) + float(char["x1"])) / 2
    cy = (float(char["top"]) + float(char["bottom"])) / 2
    return any(
        b[0] - slack <= cx <= b[2] + slack and b[1] - slack <= cy <= b[3] + slack for b in boxes
    )


def _is_white(color: object, tolerance: float) -> bool:
    if not isinstance(color, tuple):
        return False
    values = [v for v in color if isinstance(v, int | float)]  # pyright: ignore[reportUnknownVariableType]
    if len(values) != len(color):  # pyright: ignore[reportUnknownArgumentType]
        return False
    floats = [float(v) for v in values]  # pyright: ignore[reportUnknownArgumentType]
    if len(floats) in (1, 3):
        return all(v >= 1.0 - tolerance for v in floats)
    if len(floats) == 4:
        return all(v <= tolerance for v in floats)
    return False


def _effective_size(char: Char) -> float:
    """Font size as drawn; for vertical text pdfplumber reports the advance as `size`."""
    return float(char["size"]) if char.get("upright", True) else float(char["width"])


def _on_a_fill(
    words: Sequence[Sequence[Char]], config: IngestConfig, dark_share: Callable[[BBox], float]
) -> set[int]:
    """`id(char)` of white characters whose word sits on something that is not white (a banner,
    a badge, a photo), judged from the rendered page: such text is plainly visible."""
    seen: set[int] = set()
    for word in words:
        white = [c for c in word if _is_white(c.get("non_stroking_color"), config.white_tolerance)]
        if not white:
            continue
        box = (
            min(float(c["x0"]) for c in white),
            min(float(c["top"]) for c in white),
            max(float(c["x1"]) for c in white),
            max(float(c["bottom"]) for c in white),
        )
        if dark_share(box) >= _FILL_SHARE:
            seen.update(id(c) for c in white)
    return seen


def classify_hidden_chars(
    chars: Sequence[Char],
    words: Sequence[Sequence[Char]],
    page_box: BBox,
    invisible: Sequence[BBox],
    images: Sequence[BBox],
    config: IngestConfig,
    dark_share: Callable[[BBox], float] | None = None,
) -> dict[int, HiddenReason | None]:
    """Map `id(char)` to its hidden reason, or None for an OCR layer that is dropped silently.

    Characters absent from the result are visible. `words` are the page's words (with their
    chars) and decide `off_page` versus `clipped` per word.
    """
    reasons: dict[int, HiddenReason | None] = {}
    backed = _on_a_fill(words, config, dark_share) if dark_share else set[int]()
    for char in chars:
        if invisible and _centre_in(char, invisible):
            reasons[id(char)] = (
                None if images and _centre_in(char, images) else ("invisible_render_mode")
            )
        elif id(char) not in backed and _is_white(
            char.get("non_stroking_color"), config.white_tolerance
        ):
            reasons[id(char)] = "white_text"
        elif _effective_size(char) < config.tiny_font_pt:
            reasons[id(char)] = "tiny_text"
    px0, ptop, px1, pbottom = page_box
    for word in words:
        x0 = min(float(c["x0"]) for c in word)
        x1 = max(float(c["x1"]) for c in word)
        top = min(float(c["top"]) for c in word)
        bottom = max(float(c["bottom"]) for c in word)
        if x1 <= px0 or x0 >= px1 or bottom <= ptop or top >= pbottom:
            reason: HiddenReason = "off_page"
        elif x0 < px0 or x1 > px1 or top < ptop or bottom > pbottom:
            reason = "clipped"
        else:
            continue
        for char in word:
            reasons.setdefault(id(char), reason)
    return reasons


@dataclass
class _Run:
    reason: HiddenReason
    box: list[float]
    count: int


def hidden_issues(
    document_id: str,
    page_no: int,
    chars: Sequence[Char],
    reasons: Mapping[int, HiddenReason | None],
    line_tolerance: float,
) -> tuple[IngestIssue, ...]:
    """One issue per run of same-reason hidden characters on one line, in page order."""
    runs: list[_Run] = []
    for char in chars:
        reason = reasons.get(id(char))
        if reason is None or not str(char.get("text", "")).strip():
            continue
        box = [float(char["x0"]), float(char["top"]), float(char["x1"]), float(char["bottom"])]
        last = runs[-1] if runs else None
        if last and last.reason == reason and abs(last.box[1] - box[1]) <= line_tolerance:
            last.box = [
                min(last.box[0], box[0]),
                min(last.box[1], box[1]),
                max(last.box[2], box[2]),
                max(last.box[3], box[3]),
            ]
            last.count += 1
        else:
            runs.append(_Run(reason, box, 1))
    runs.sort(key=lambda run: (round(run.box[1], 1), run.box[0]))
    return tuple(
        IngestIssue(
            kind="hidden_text_present",
            document_id=document_id,
            page_no=page_no,
            bbox=(run.box[0], run.box[1], run.box[2], run.box[3]),
            detail=f"{run.count} hidden characters ({run.reason}) excluded from tokens",
            reason=run.reason,
        )
        for run in runs
    )
