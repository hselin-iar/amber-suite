"""VLM page route (DOC3-overall §3.3), used only when `vlm_enabled` (default false).

No model gateway exists yet, so the caller is injected (`VlmCaller`). It receives the page PNG
at the OCR dpi and returns words with pixel boxes and a confidence. A VLM result is tier
`document_vlm` downstream and must pass V2 against text or OCR tokens of the same region; this
module only produces the tokens.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from amber.core.ingest.models import PageData, Token
from amber.core.ingest.render import render_page

__all__ = ["VlmCaller", "VlmWord", "vlm_page"]


@dataclass(frozen=True)
class VlmWord:
    text: str
    bbox_px: tuple[float, float, float, float] | None
    """(x0, top, x1, bottom) in pixels of the PNG the caller received."""
    confidence: float


class VlmCaller(Protocol):
    def __call__(self, png: bytes, *, page_no: int, dpi: int) -> Sequence[VlmWord]: ...


def vlm_page(
    path: Path,
    document_id: str,
    page_no: int,
    caller: VlmCaller,
    *,
    width: float,
    height: float,
    rotation: int,
    dpi: int,
) -> PageData:
    words = caller(render_page(path, page_no, dpi), page_no=page_no, dpi=dpi)
    scale = 72.0 / dpi
    tokens: list[Token] = []
    text = ""
    for word in words:
        if tokens:
            text += " "
        start = len(text)
        text += word.text
        box = word.bbox_px
        tokens.append(
            Token(
                idx=len(tokens),
                text=word.text,
                bbox=None
                if box is None
                else (box[0] * scale, box[1] * scale, box[2] * scale, box[3] * scale),
                confidence=word.confidence,
                char_span=(start, len(text)),
            )
        )
    return PageData(
        document_id=document_id,
        page_no=page_no,
        width=width,
        height=height,
        rotation=rotation,
        route="vlm",
        tokens=tuple(tokens),
        text=text,
    )
