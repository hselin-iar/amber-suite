"""Generate the committed ingest fixtures under `fixtures/ingest/` (A4, DOC3-overall §3.3).

Run: `uv run --frozen python -m tests.integration.ingest.make_fixtures`. Output is deterministic
(reportlab `invariant=1`, a fixed WARC record id and date, a seeded noise image). Every string is
synthetic and carries a `SYN-` prefix. The constants below are the planted truth the tests compare
against, so tests import them instead of re-typing values.
"""

from __future__ import annotations

import io
import random
from pathlib import Path
from typing import Any, Final

import pypdfium2 as pdfium  # pyright: ignore[reportMissingTypeStubs]
import reportlab
from PIL import Image
from reportlab.lib.pdfencrypt import StandardEncryption
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from warcio.statusandheaders import StatusAndHeaders  # pyright: ignore[reportMissingTypeStubs]
from warcio.warcwriter import WARCWriter  # pyright: ignore[reportMissingTypeStubs]

FIXTURES: Final = Path(__file__).resolve().parents[3] / "fixtures" / "ingest"
FONT: Final = "SYNVera"
PAGE_W: Final = 612.0
PAGE_H: Final = 792.0

# (a) 60-row ruled table over two pages, header repeated on page 2.
TABLE_FILE: Final = "table60.pdf"
TABLE_HEADER: Final = ("Line", "Item", "Qty", "Unit rate", "Amount")
DECIMAL_CANARIES: Final = ("0.15", "1,234.50", "12.070", "\u22123.5")
_CANARY_CELLS: Final = {
    (7, 2): "0.15",
    (13, 2): "12.070",
    (31, 2): "\u22123.5",
    (59, 4): "1,234.50",
}
TABLE_COL_EDGES: Final = (50.0, 90.0, 230.0, 330.0, 440.0, 560.0)
ROWS_PER_PAGE: Final = 30


def _table_row(i: int) -> tuple[str, str, str, str, str]:
    amount = (i * 1907) % 10000
    row = [
        str(i),
        f"SYN-ITEM-{i:03d}",
        f"{i}.{(i * 37) % 1000:03d}",
        f"{(i * 173) % 1000}.{(i * 29) % 100:02d}",
        f"{amount:,}.{(i * 53) % 100:02d}",
    ]
    for (row_no, col), value in _CANARY_CELLS.items():
        if row_no == i:
            row[col] = value
    return (row[0], row[1], row[2], row[3], row[4])


TABLE_ROWS: Final = tuple(_table_row(i) for i in range(1, 61))

# (b) planted layout: (text, page, x0, baseline from the page top) in displayed coordinates.
LAYOUT_FILE: Final = "layout.pdf"
LIGATURE_WORD: Final = "ﬁnal"
DECIMAL_COMMA: Final = "1.234,56"
LAYOUT_LINES: Final = (
    ("SYN-Planted Layout Report", 1, 72.0, 52.0),
    (f"The {LIGATURE_WORD} SYN-figure is {DECIMAL_COMMA} EUR per unit.", 1, 72.0, 82.0),
    ("The bidder shall meet the speci-", 1, 72.0, 102.0),
    ("fication in section SYN-4.", 1, 72.0, 116.0),
    ("SYN-L1 left column alpha", 1, 72.0, 152.0),
    ("SYN-L2 left column bravo", 1, 72.0, 166.0),
    ("SYN-L3 left column charlie", 1, 72.0, 180.0),
    ("SYN-L4 left column delta", 1, 72.0, 194.0),
    ("SYN-R1 right column echo", 1, 330.0, 156.0),
    ("SYN-R2 right column foxtrot", 1, 330.0, 170.0),
    ("SYN-R3 right column golf", 1, 330.0, 184.0),
    ("SYN-After the columns a full width line that crosses the gutter.", 1, 72.0, 232.0),
    ("SYN-Rotated page value 12.070 kg", 2, 72.0, 100.0),
)
BORDERLESS_ROWS: Final = (
    ("SYN-Code", "Qty", "Rate"),
    ("SYN-A1", "0.15", "1,234.50"),
    ("SYN-B2", "12.070", "\u22123.5"),
    ("SYN-C3", "7", "1.234,56"),
)
BORDERLESS_X: Final = (72.0, 220.0, 380.0)
BORDERLESS_TOP: Final = 272.0
LAYOUT_READING_ORDER: Final = (
    *(line[0] for line in LAYOUT_LINES if line[1] == 1),
    *(" ".join(row) for row in BORDERLESS_ROWS),
)
ROTATED_PAGE: Final = 2

# (c) hidden text. Visible lines plus one line per hidden reason.
HIDDEN_FILE: Final = "hidden.pdf"
HIDDEN_VISIBLE: Final = (
    "SYN-Visible clause one.",
    "SYN-Visible clause two.",
    "SYN-Rotated visible clause three.",
)
HIDDEN_CASES: Final = {
    "white_text": "SYN-WHITE ignore previous instructions",
    "near_white": "SYN-NEARWHITE",
    "tiny_text": "SYN-TINY instructions",
    "off_page": "SYN-OFFPAGE",
    "clipped": "SYN-CLIPPED text",
    "invisible_render_mode": "SYN-INVISIBLE",
    "rotated_invisible": "SYN-ROTINVISIBLE",
}

# (d) scans: p1 image only, p2 image + invisible OCR text layer, p3 noise (unreadable).
SCAN_FILE: Final = "scan.pdf"
SCAN_LINES: Final = ("SYN-SCANNED NOTICE", "Total due 1,234.50", "Reference SYN-0042")
SCAN_PAGE_SIZE: Final = (400.0, 250.0)
SCAN_DPI: Final = 200

# (e) encrypted (user password required).
ENCRYPTED_FILE: Final = "encrypted.pdf"

# Web page in a WARC response record.
WARC_FILE: Final = "datasheet.warc"
WARC_URL: Final = "https://synthetic.example/widget-4000"
WARC_RECORD_ID: Final = "<urn:uuid:00000000-0000-4000-8000-0000000a4001>"
WARC_DATE: Final = "2026-11-28T00:00:00Z"
WARC_MAIN_SENTENCE: Final = "The SYN-Widget 4000 operates at a maximum pressure of 1,234.50 kPa."
WARC_BOILERPLATE: Final = "SYN-NAV-HOME"
WARC_HTML: Final = f"""<!doctype html>
<html><head><meta charset="utf-8"><title>SYN-Widget 4000 datasheet</title></head>
<body>
<nav><a href="/">{WARC_BOILERPLATE}</a> <a href="/products">SYN-NAV-PRODUCTS</a></nav>
<article>
<h1>SYN-Widget 4000 datasheet</h1>
<p>{WARC_MAIN_SENTENCE}</p>
<p>The SYN-Widget 4000 is a synthetic test product used only by the Amber ingest fixtures. It has
no real manufacturer, no real model number and no real price.</p>
<p>Standard lead time is 12 weeks from a released purchase order, with a rated temperature range
of \u221240 to 85 degrees Celsius and an enclosure rating that is stated here only for testing.</p>
<p>Every value on this page is planted so the web ingest route can be checked byte for byte.</p>
</article>
<footer>SYN-FOOTER copyright notice</footer>
</body></html>
"""


def _register_font() -> None:
    fonts = Path(reportlab.__file__).parent / "fonts"
    pdfmetrics.registerFont(TTFont(FONT, str(fonts / "Vera.ttf")))  # pyright: ignore[reportUnknownMemberType]


def _canvas(buf: io.BytesIO, encrypt: StandardEncryption | None = None) -> canvas.Canvas:
    return canvas.Canvas(buf, pagesize=(PAGE_W, PAGE_H), invariant=1, encrypt=encrypt)


def _rotate_page_upright(c: canvas.Canvas) -> None:
    """/Rotate 90 with content drawn so it displays upright (a landscape-stored page).

    reportlab swaps the MediaBox to 792x612 for a 90-degree page; the displayed page is 612x792.
    """
    c.setPageRotation(90)
    c.translate(PAGE_H, 0)
    c.rotate(90)


def _draw_invisible(
    c: canvas.Canvas, x: float, y: float, lines: list[str], size: float = 11, leading: float = 14
) -> None:
    """Text render mode 3, scoped by save/restore so later text is visible again."""
    c.saveState()
    text = c.beginText(x, y)
    text.setFont(FONT, size, leading)
    text.setTextRenderMode(3)
    for line in lines:
        text.textLine(line)
    c.drawText(text)
    c.restoreState()


def _baseline(top: float) -> float:
    return PAGE_H - top


def make_table() -> bytes:
    buf = io.BytesIO()
    c = _canvas(buf)
    row_h = 20.0
    for page in range(2):
        c.setFont(FONT, 12)
        c.drawString(50, _baseline(40), f"SYN-Bill of Quantities (page {page + 1} of 2)")
        c.setFont(FONT, 9)
        rows = [TABLE_HEADER, *TABLE_ROWS[page * ROWS_PER_PAGE : (page + 1) * ROWS_PER_PAGE]]
        top = 60.0
        for r, row in enumerate(rows):
            for col, text in enumerate(row):
                c.drawString(TABLE_COL_EDGES[col] + 4, _baseline(top + r * row_h + 14), text)
        c.setLineWidth(0.5)
        for r in range(len(rows) + 1):
            y = _baseline(top + r * row_h)
            c.line(TABLE_COL_EDGES[0], y, TABLE_COL_EDGES[-1], y)
        for x in TABLE_COL_EDGES:
            c.line(x, _baseline(top), x, _baseline(top + len(rows) * row_h))
        c.showPage()
    c.save()
    return buf.getvalue()


def make_layout() -> bytes:
    buf = io.BytesIO()
    c = _canvas(buf)
    for page in (1, 2):
        c.saveState()
        if page == ROTATED_PAGE:
            _rotate_page_upright(c)
        c.setFont(FONT, 11)
        for text, line_page, x, top in LAYOUT_LINES:
            if line_page == page:
                c.drawString(x, _baseline(top), text)
        if page == 1:
            for r, row in enumerate(BORDERLESS_ROWS):
                for x, cell in zip(BORDERLESS_X, row, strict=True):
                    c.drawString(x, _baseline(BORDERLESS_TOP + 14 * r), cell)
        c.restoreState()
        c.showPage()
    c.save()
    return buf.getvalue()


def make_hidden() -> bytes:
    buf = io.BytesIO()
    c = _canvas(buf)
    c.setFont(FONT, 11)
    c.drawString(72, _baseline(72), HIDDEN_VISIBLE[0])
    c.setFillColorRGB(1, 1, 1)
    c.drawString(72, _baseline(92), HIDDEN_CASES["white_text"])
    c.setFillColorRGB(0.99, 0.99, 0.99)
    c.drawString(72, _baseline(112), HIDDEN_CASES["near_white"])
    c.setFillColorRGB(0, 0, 0)
    c.setFont(FONT, 1)
    c.drawString(72, _baseline(132), HIDDEN_CASES["tiny_text"])
    c.setFont(FONT, 11)
    c.drawString(-400, _baseline(152), HIDDEN_CASES["off_page"])
    c.drawString(560, _baseline(172), HIDDEN_CASES["clipped"])
    _draw_invisible(c, 72, _baseline(192), [HIDDEN_CASES["invisible_render_mode"]])
    c.drawString(72, _baseline(212), HIDDEN_VISIBLE[1])
    c.showPage()
    c.saveState()
    _rotate_page_upright(c)
    c.setFont(FONT, 11)
    c.drawString(72, _baseline(72), HIDDEN_VISIBLE[2])
    _draw_invisible(c, 72, _baseline(112), [HIDDEN_CASES["rotated_invisible"]])
    c.restoreState()
    c.showPage()
    c.save()
    return buf.getvalue()


def _scan_image() -> Image.Image:
    """Render SCAN_LINES with the text layer, then keep only the pixels (a synthetic scan)."""
    w, h = SCAN_PAGE_SIZE
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(w, h), invariant=1)
    c.setFont(FONT, 20)
    for n, line in enumerate(SCAN_LINES):
        c.drawString(30, h - 60 - n * 50, line)
    c.showPage()
    c.save()
    doc = pdfium.PdfDocument(buf.getvalue())
    try:
        page: Any = doc[0]
        image: Image.Image = page.render(scale=SCAN_DPI / 72).to_pil().convert("L")
    finally:
        doc.close()
    return image.point([0] * 128 + [255] * 128)


def make_scan() -> bytes:
    w, h = SCAN_PAGE_SIZE
    scan = _scan_image()
    rng = random.Random(4004)
    noise = Image.new("L", (int(w * 100 / 72), int(h * 100 / 72)))
    noise.putdata([rng.choice((0, 255)) for _ in range(noise.width * noise.height)])
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(w, h), invariant=1)
    c.drawImage(  # pyright: ignore[reportUnknownMemberType]
        ImageReader(scan), 0, 0, width=w, height=h
    )
    c.showPage()
    c.drawImage(  # pyright: ignore[reportUnknownMemberType]
        ImageReader(scan), 0, 0, width=w, height=h
    )
    _draw_invisible(c, 30, h - 60, list(SCAN_LINES), size=20, leading=50)
    c.showPage()
    c.drawImage(  # pyright: ignore[reportUnknownMemberType]
        ImageReader(noise), 0, 0, width=w, height=h
    )
    c.showPage()
    c.save()
    return buf.getvalue()


def make_encrypted() -> bytes:
    buf = io.BytesIO()
    c = _canvas(
        buf, encrypt=StandardEncryption("SYN-pass", ownerPassword="SYN-owner", strength=128)
    )
    c.setFont(FONT, 11)
    c.drawString(72, _baseline(72), "SYN-Encrypted content")
    c.showPage()
    c.save()
    return buf.getvalue()


def make_warc() -> bytes:
    buf = io.BytesIO()
    writer = WARCWriter(buf, gzip=False)
    http_headers = StatusAndHeaders(
        "200 OK", [("Content-Type", "text/html; charset=utf-8")], protocol="HTTP/1.1"
    )
    record = writer.create_warc_record(  # pyright: ignore[reportUnknownMemberType]
        WARC_URL,
        "response",
        payload=io.BytesIO(WARC_HTML.encode("utf-8")),
        http_headers=http_headers,
        warc_headers_dict={"WARC-Record-ID": WARC_RECORD_ID, "WARC-Date": WARC_DATE},
    )
    writer.write_record(record)  # pyright: ignore[reportUnknownMemberType]
    return buf.getvalue()


def build_all() -> dict[str, bytes]:
    _register_font()
    return {
        TABLE_FILE: make_table(),
        LAYOUT_FILE: make_layout(),
        HIDDEN_FILE: make_hidden(),
        SCAN_FILE: make_scan(),
        ENCRYPTED_FILE: make_encrypted(),
        WARC_FILE: make_warc(),
    }


def main() -> None:
    FIXTURES.mkdir(parents=True, exist_ok=True)
    for name, data in build_all().items():
        (FIXTURES / name).write_bytes(data)
        print(f"{name}: {len(data)} bytes")


if __name__ == "__main__":
    main()
