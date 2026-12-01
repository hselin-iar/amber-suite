"""OCR route (DOC3-overall §3.3): Tesseract tokens in PDF points; unreadable pages reported."""

from __future__ import annotations

import math
import shutil

import pytest

from amber.core.ingest import IngestConfig, parse_page, render_page, scan_issues
from tests.integration.ingest.make_fixtures import SCAN_DPI, SCAN_FILE, SCAN_LINES, SCAN_PAGE_SIZE
from tests.unit.ingest.conftest import Register

pytestmark = pytest.mark.skipif(
    shutil.which("tesseract") is None, reason="tesseract binary not installed"
)


@pytest.mark.parametrize("page_no", [1, 2])
def test_scanned_page_is_read_by_ocr(
    register: Register, config: IngestConfig, page_no: int
) -> None:
    record, path = register(SCAN_FILE)
    page = parse_page(record, path, page_no, config)
    assert page.route == "ocr"
    assert page.text.split("\n") == list(SCAN_LINES)
    for token in page.tokens:
        assert token.confidence is not None
        assert 0 <= token.confidence <= 1
        assert token.char_span is not None
        assert page.text[token.char_span[0] : token.char_span[1]] == token.text


def test_ocr_boxes_are_in_pdf_points(register: Register, config: IngestConfig) -> None:
    record, path = register(SCAN_FILE)
    page = parse_page(record, path, 1, config)
    first = page.tokens[0]
    assert first.bbox is not None
    w, h = SCAN_PAGE_SIZE
    # The scan draws its first line at x=30 pt, baseline 60 pt below the top, 20 pt type.
    assert abs(first.bbox[0] - 30) < 3
    assert 40 < first.bbox[1] < 60 < first.bbox[3] < 66
    assert all(t.bbox is not None and t.bbox[2] <= w and t.bbox[3] <= h for t in page.tokens)
    assert SCAN_DPI == 200


def test_noise_page_is_reported_unreadable_never_silent(
    register: Register, config: IngestConfig
) -> None:
    record, path = register(SCAN_FILE)
    issues = scan_issues(record, path, config)
    assert [(i.kind, i.page_no) for i in issues] == [("page_unreadable", 3)]
    assert issues[0].document_id == record.document_id


def test_render_page_png_size_follows_dpi(register: Register) -> None:
    from io import BytesIO

    from PIL import Image

    record, path = register(SCAN_FILE)
    del record
    with Image.open(BytesIO(render_page(path, 1, 150))) as image:
        assert image.format == "PNG"
        assert image.size == (math.ceil(400 * 150 / 72), math.ceil(250 * 150 / 72))
