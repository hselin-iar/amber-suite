"""reportlab -> PDF for adversarial layouts (rotated, tiny, overlapping text).

Byte-stable through reportlab's invariant mode (fixed 2000-01-01 dates, fixed document id).
"""

from __future__ import annotations

import io
from collections.abc import Sequence

from pydantic import Field

from amber.core.contract.base import StrictModel

__all__ = ["Block", "render_blocks"]


class Block(StrictModel):
    """One run of text placed at `(x, y)` points from the bottom-left, rotated counter-clockwise."""

    text: str
    x: float
    y: float
    font_size: float = Field(default=10, gt=0)
    rotation: float = 0
    font: str = "Helvetica"


def render_blocks(pages: Sequence[Sequence[Block]]) -> bytes:
    """One US-letter page per entry of `pages`, each block drawn in order."""
    if not pages:
        raise ValueError("render_blocks needs at least one page")
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen.canvas import Canvas

    buf = io.BytesIO()
    canvas = Canvas(buf, pagesize=letter, invariant=1, pageCompression=1)
    for page in pages:
        for block in page:
            canvas.saveState()
            canvas.translate(block.x, block.y)
            canvas.rotate(block.rotation)
            canvas.setFont(block.font, block.font_size)
            canvas.drawString(0, 0, block.text)
            canvas.restoreState()
        canvas.showPage()
    canvas.save()
    return buf.getvalue()
