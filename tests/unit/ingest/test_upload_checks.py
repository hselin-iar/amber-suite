"""Upload classification and image validation."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from PIL import Image

from amber.core.ingest import (
    DocumentUnreadable,
    InMemoryDocumentRepo,
    OriginalStore,
    Provenance,
    classify_uploaded_document,
    register_document,
    render_page,
)
from amber.core.ingest import register as register_module

CSI = b"""SECTION 26 32 13 - ENGINE GENERATORS
PART 1 - GENERAL
Submit product data and technical data. Sound level data shall be included.
PART 2 - PRODUCTS
Generator set shall be listed to UL 2200 and meet EPA Tier 2. Standby rating 500 kW.
Performance data, fuel consumption, dimensions and weight, electrical ratings, prime rating.
PART 3 - EXECUTION
Install per manufacturer instructions.
"""
RFQ = b"""REQUEST FOR QUOTATION
State unit price, total price, lump sum, subtotal and payment terms. Validity for 90 days.
FOB site. Incoterms apply. Price schedule below. $ 0
"""
OEM = b"""GenSet X500 Data Sheet
Technical data. Standby rating 500 kW. UL 2200. Fuel consumption. Sound level.
"""
QUOTE = b"""Quotation No: Q-100
Prepared for Example Co in response to your Request for Quotation, Section 26 32 13.
Unit price $ 1,000. Total price $ 2,000. Payment terms net 30. We shall provide one unit.
"""


@pytest.mark.parametrize(
    ("name", "data", "expected"),
    [
        ("26 32 13.txt", CSI, "spec"),
        ("package.txt", RFQ, "spec"),
        ("RFQ-7.txt", b"Please state unit price and total price. Payment terms.", "spec"),
        ("x500.txt", OEM, "vendor_sheet"),
        ("acme.txt", QUOTE, "quote"),
        ("acme_quote_for_RFQ-7.txt", QUOTE, "quote"),
        ("site_inspection.txt", b"Visit notes.", "submittal"),
        ("voltage_study.txt", b"Notes.", "submittal"),
        ("stage_2_template.txt", b"Notes.", "submittal"),
        ("forbidden_items.txt", b"Notes.", "submittal"),
        ("genset_nameplate.txt", b"Notes.", "nameplate"),
        ("equipment-tag.txt", b"Notes.", "nameplate"),
        ("spec_26.txt", b"Notes.", "spec"),
    ],
)
def test_classification(name: str, data: bytes, expected: str) -> None:
    assert classify_uploaded_document(data, filename=name) == expected


def _image(fmt: str, size: tuple[int, int] = (200, 100), orientation: int | None = None) -> bytes:
    image = Image.effect_noise(size, 64).convert("RGB")
    exif = Image.Exif()
    if orientation is not None:
        exif[0x0112] = orientation
    out = io.BytesIO()
    image.save(out, format=fmt, exif=exif)
    return out.getvalue()


def _register(tmp_path: Path, data: bytes):
    return register_document(
        InMemoryDocumentRepo(),
        OriginalStore(tmp_path),
        scope_id="S",
        data=data,
        doc_type="nameplate",
        provenance=Provenance(origin="user"),
    )


@pytest.mark.parametrize("fmt", ["PNG", "JPEG"])
def test_truncated_or_corrupt_image_is_refused(tmp_path: Path, fmt: str) -> None:
    good = _image(fmt)
    for bad in (good[: len(good) // 2], good[:12] + b"\x00" * 64):
        with pytest.raises(DocumentUnreadable):
            _register(tmp_path, bad)
    assert _register(tmp_path, good).page_count == 1


def test_oversized_image_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(register_module, "MAX_IMAGE_PIXELS", 10_000)
    with pytest.raises(DocumentUnreadable):
        _register(tmp_path, _image("PNG"))


def test_exif_orientation_is_applied(tmp_path: Path) -> None:
    path = tmp_path / "rotated.jpg"
    path.write_bytes(_image("JPEG", orientation=6))
    assert register_module.image_size(path) == (100, 200)
    with Image.open(io.BytesIO(render_page(path, 1, 150))) as rendered:
        assert rendered.size == (100, 200)
