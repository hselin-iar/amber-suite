"""Planted-layout PDF: bboxes, rotation, ligature, hyphenation, multi-column reading order."""

from __future__ import annotations

from amber.core.ingest import IngestConfig, PageData, parse_page
from tests.integration.ingest.make_fixtures import (
    LAYOUT_FILE,
    LAYOUT_LINES,
    LAYOUT_READING_ORDER,
    LIGATURE_WORD,
    ROTATED_PAGE,
)
from tests.unit.ingest.conftest import Register


def _at(page: PageData, word: str, x0: float, baseline: float) -> bool:
    return any(
        t.text == word
        and t.bbox is not None
        and abs(t.bbox[0] - x0) < 0.01
        and t.bbox[1] < baseline < t.bbox[3]
        for t in page.tokens
    )


def test_planted_strings_are_at_planted_bboxes(register: Register, config: IngestConfig) -> None:
    record, path = register(LAYOUT_FILE)
    pages = {n: parse_page(record, path, n, config) for n in (1, 2)}
    for text, page_no, x0, baseline in LAYOUT_LINES:
        assert _at(pages[page_no], text.split(" ")[0], x0, baseline), text


def test_rotated_page_is_normalised_upright(register: Register, config: IngestConfig) -> None:
    record, path = register(LAYOUT_FILE)
    page = parse_page(record, path, ROTATED_PAGE, config)
    assert page.rotation == 90
    assert (page.width, page.height) == (612, 792)
    assert page.text == "SYN-Rotated page value 12.070 kg"


def test_reading_order_clusters_columns(register: Register, config: IngestConfig) -> None:
    record, path = register(LAYOUT_FILE)
    page = parse_page(record, path, 1, config)
    assert page.text.split("\n") == list(LAYOUT_READING_ORDER)
    assert [t.idx for t in page.tokens] == list(range(len(page.tokens)))


def test_char_spans_index_page_text(register: Register, config: IngestConfig) -> None:
    record, path = register(LAYOUT_FILE)
    page = parse_page(record, path, 1, config)
    for token in page.tokens:
        assert token.char_span is not None
        start, end = token.char_span
        assert page.text[start:end] == token.text
    assert page.text_layer_chars == sum(1 for ch in page.text if not ch.isspace())


def test_ligature_and_hyphenation_are_kept_raw(register: Register, config: IngestConfig) -> None:
    record, path = register(LAYOUT_FILE)
    texts = [t.text for t in parse_page(record, path, 1, config).tokens]
    assert LIGATURE_WORD in texts
    assert "speci-" in texts
    assert "fication" in texts


def test_tokens_carry_font_size_and_colour(register: Register, config: IngestConfig) -> None:
    record, path = register(LAYOUT_FILE)
    token = parse_page(record, path, 1, config).tokens[0]
    assert token.font is not None
    assert "Vera" in token.font
    assert token.size == 11
    assert token.color == "#000000"
    assert token.confidence is None
