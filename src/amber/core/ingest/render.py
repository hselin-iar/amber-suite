"""Page images via pypdfium2 (DOC3-overall §3.3): 150 dpi for the UI, 300 dpi for OCR and VLM.

pdfium applies the page's /Rotate, so the image is in the same displayed frame as the tokens.
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium  # pyright: ignore[reportMissingTypeStubs]

__all__ = ["render_page"]


def render_page(path: Path, page_no: int, dpi: int) -> bytes:
    """PNG bytes of page `page_no` (1-based) at `dpi`."""
    document = pdfium.PdfDocument(path)
    try:
        page: Any = document[page_no - 1]
        bitmap: Any = page.render(scale=dpi / 72)
        buffer = io.BytesIO()
        bitmap.to_pil().save(buffer, format="PNG")
        return buffer.getvalue()
    finally:
        document.close()
