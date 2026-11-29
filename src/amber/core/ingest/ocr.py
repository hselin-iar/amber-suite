"""OCR route (DOC3-overall §3.3): Tesseract via pytesseract on a 300 dpi pypdfium2 render.

Word boxes are mapped from pixels back to PDF points in the displayed frame; each token carries
Tesseract's word confidence scaled to [0, 1]. Tokens keep Tesseract's reading order (block,
paragraph, line).
"""

from __future__ import annotations

import io
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, cast

import pytesseract  # pyright: ignore[reportMissingTypeStubs]
from PIL import Image

from amber.core.ingest.models import PageData, Token
from amber.core.ingest.render import render_page

__all__ = ["OcrWord", "ocr_page", "ocr_words", "tokens_from_words"]

OcrWord = tuple[str, tuple[float, float, float, float], float, tuple[int, int, int]]
"""(text, pixel bbox x0, top, x1, bottom, confidence 0..1, (block, paragraph, line))."""


def ocr_words(png: bytes) -> list[OcrWord]:
    with Image.open(io.BytesIO(png)) as image:
        data = cast(
            "Mapping[str, Sequence[Any]]",
            pytesseract.image_to_data(  # pyright: ignore[reportUnknownMemberType]
                image,
                output_type=pytesseract.Output.DICT,  # pyright: ignore[reportUnknownMemberType]
            ),
        )
    words: list[OcrWord] = []
    for i, raw in enumerate(data["text"]):
        text = str(raw).strip()
        confidence = float(data["conf"][i])
        if not text or confidence < 0:
            continue
        left, top = float(data["left"][i]), float(data["top"][i])
        box = (left, top, left + float(data["width"][i]), top + float(data["height"][i]))
        line = (int(data["block_num"][i]), int(data["par_num"][i]), int(data["line_num"][i]))
        words.append((text, box, confidence / 100.0, line))
    return words


def tokens_from_words(words: Sequence[OcrWord], dpi: int) -> tuple[tuple[Token, ...], str]:
    """Tokens in PDF points with char spans into the page text (newline between lines)."""
    scale = 72.0 / dpi
    tokens: list[Token] = []
    text = ""
    previous: tuple[int, int, int] | None = None
    for word, (x0, top, x1, bottom), confidence, line in words:
        if previous is not None:
            text += " " if line == previous else "\n"
        previous = line
        start = len(text)
        text += word
        tokens.append(
            Token(
                idx=len(tokens),
                text=word,
                bbox=(x0 * scale, top * scale, x1 * scale, bottom * scale),
                confidence=confidence,
                char_span=(start, len(text)),
            )
        )
    return tuple(tokens), text


def ocr_page(
    path: Path,
    document_id: str,
    page_no: int,
    *,
    width: float,
    height: float,
    rotation: int,
    dpi: int,
) -> PageData:
    tokens, text = tokens_from_words(ocr_words(render_page(path, page_no, dpi)), dpi)
    return PageData(
        document_id=document_id,
        page_no=page_no,
        width=width,
        height=height,
        rotation=rotation,
        route="ocr",
        tokens=tokens,
        text_layer_chars=0,
        text=text,
    )
