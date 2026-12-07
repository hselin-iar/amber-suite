"""Page images via pypdfium2 (DOC3-overall §3.3): 150 dpi for the UI, 300 dpi for OCR and VLM.

pdfium applies the page's /Rotate, so the image is in the same displayed frame as the tokens.
"""

from __future__ import annotations

import io
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium  # pyright: ignore[reportMissingTypeStubs]
from PIL import Image, ImageDraw, ImageOps

from amber.core.ingest.register import is_image

__all__ = ["crop_region", "dark_share_reader", "render_page"]


def render_page(path: Path, page_no: int, dpi: int) -> bytes:
    """PNG bytes of page `page_no` (1-based) at `dpi` (supports PDF and image files)."""
    with path.open("rb") as fh:
        head = fh.read(32)
    if is_image(head):
        if page_no != 1:
            raise IndexError(f"image document {path.name} has only page 1")
        with Image.open(path) as im:
            upright: Image.Image = ImageOps.exif_transpose(im)
            rgb = upright.convert("RGBA" if upright.mode in ("P", "LA") else "RGB")
            buf = io.BytesIO()
            rgb.save(buf, format="PNG")
            return buf.getvalue()
    document = pdfium.PdfDocument(path)
    try:
        page: Any = document[page_no - 1]
        bitmap: Any = page.render(scale=dpi / 72)
        buffer = io.BytesIO()
        bitmap.to_pil().save(buffer, format="PNG")
        return buffer.getvalue()
    finally:
        document.close()


def dark_share_reader(
    path: Path, page_no: int, cropbox: tuple[float, float, float, float]
) -> Callable[[tuple[float, float, float, float]], float]:
    """Share of a box (points, top-left origin) that renders as anything but white. The page is
    rendered once, on the first question."""
    cache: list[Image.Image] = []
    scale = 2.0

    def share(box: tuple[float, float, float, float]) -> float:
        if not cache:
            cache.append(Image.open(io.BytesIO(render_page(path, page_no, int(72 * scale)))))
            cache[0] = cache[0].convert("L")
        image = cache[0]
        left, top = cropbox[0], cropbox[1]
        area = (
            max(0, int((box[0] - left) * scale)),
            max(0, int((box[1] - top) * scale)),
            min(image.width, int((box[2] - left) * scale)),
            min(image.height, int((box[3] - top) * scale)),
        )
        if area[2] <= area[0] or area[3] <= area[1]:
            return 0.0
        counts = image.crop(area).histogram()
        return sum(counts[:230]) / max(1, sum(counts))

    return share


def crop_region(
    path: Path,
    page_no: int,
    bbox: tuple[float, float, float, float] | None = None,
    *,
    dpi: int = 150,
    pad_px: int = 24,
    pad_x_px: int = 320,
    highlight: bool = True,
    box_1000: tuple[float, float, float, float] | None = None,
) -> bytes:
    """Render `page_no` at `dpi` and optionally crop `(x0, top, x1, bottom)` or `box_1000`."""
    png = render_page(path, page_no, dpi)
    if bbox is None and box_1000 is None:
        return png
    with path.open("rb") as fh:
        head = fh.read(32)
    with Image.open(io.BytesIO(png)) as im:
        img = im.convert("RGB")
        if box_1000 is not None:
            ymin, xmin, ymax, xmax = box_1000
            raw_x0 = max(0, min(img.width - 1, int(xmin / 1000.0 * img.width)))
            raw_y0 = max(0, min(img.height - 1, int(ymin / 1000.0 * img.height)))
            raw_x1 = max(raw_x0 + 1, min(img.width, int(xmax / 1000.0 * img.width)))
            raw_y1 = max(raw_y0 + 1, min(img.height, int(ymax / 1000.0 * img.height)))
        else:
            assert bbox is not None
            scale = 1.0 if is_image(head) else dpi / 72.0
            raw_x0 = max(0, min(img.width - 1, int(bbox[0] * scale)))
            raw_y0 = max(0, min(img.height - 1, int(bbox[1] * scale)))
            raw_x1 = max(raw_x0 + 1, min(img.width, int(bbox[2] * scale)))
            raw_y1 = max(raw_y0 + 1, min(img.height, int(bbox[3] * scale)))
        # Wider than tall: the crop keeps the line around the cited value, so it reads in context.
        x0 = max(0, raw_x0 - pad_x_px)
        y0 = max(0, raw_y0 - pad_px)
        x1 = min(img.width, raw_x1 + pad_x_px)
        y1 = min(img.height, raw_y1 + pad_px)
        if highlight:
            draw = ImageDraw.Draw(img)
            bx0 = max(0, raw_x0 - 2)
            by0 = max(0, raw_y0 - 2)
            bx1 = min(img.width - 1, raw_x1 + 2)
            by1 = min(img.height - 1, raw_y1 + 2)
            if bx1 > bx0 and by1 > by0:
                draw.rectangle((bx0, by0, bx1, by1), outline=(245, 158, 11), width=3)
        cropped = img.crop((x0, y0, x1, y1))
        buf = io.BytesIO()
        cropped.save(buf, format="PNG")
        return buf.getvalue()
