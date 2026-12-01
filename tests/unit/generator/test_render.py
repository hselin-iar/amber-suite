from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path

import pytest

from amber.generator.render import Block, render_blocks, render_docx, render_typst, scan_noise

GENERIC_TEMPLATE = """
#let title = sys.inputs.at("title", default: "SYN-Untitled")
#let body = sys.inputs.at("body", default: "")
= #title
#body
"""


def _docx_template() -> bytes:
    import docx

    document = docx.Document()
    document.add_heading("Bid form", level=1)
    document.add_paragraph("Bidder: {{ bidder }}")
    document.add_paragraph("Total: {{ total }}")
    buf = io.BytesIO()
    document.save(buf)
    return buf.getvalue()


def test_typst_is_byte_stable_and_uses_inputs() -> None:
    inputs = {"title": "SYN-Spec 26 24 13", "body": "Switchboard 480 V."}
    a = render_typst(GENERIC_TEMPLATE, inputs=inputs)
    assert a.startswith(b"%PDF-")
    assert a == render_typst(GENERIC_TEMPLATE, inputs=inputs)
    assert a != render_typst(GENERIC_TEMPLATE, inputs={**inputs, "body": "Panelboard."})
    assert b"/CreationDate" not in a
    assert b"/ModDate" not in a


def test_typst_refuses_package_imports() -> None:
    with pytest.raises(ValueError, match="package"):
        render_typst('#import "@preview/tablex:0.0.8": tablex\nHi')


def test_reportlab_blocks_are_byte_stable() -> None:
    pages = [
        [Block(text="SYN-Bid total 1,000", x=72, y=700, font_size=12)],
        [Block(text="excluded: by others", x=300, y=400, font_size=7, rotation=90)],
    ]
    a = render_blocks(pages)
    assert a.startswith(b"%PDF-")
    assert a == render_blocks(pages)
    assert a != render_blocks(pages[:1])
    dates = re.findall(rb"/CreationDate \(D:(\d+)", a)
    assert dates
    assert all(d.startswith(b"2000") for d in dates)


def test_reportlab_refuses_empty_document() -> None:
    with pytest.raises(ValueError, match="page"):
        render_blocks([])


def test_docx_is_byte_stable_and_renders_context() -> None:
    template = _docx_template()
    a = render_docx(template, {"bidder": "SYN-Arc & Volt", "total": "1,000"})
    assert a == render_docx(template, {"bidder": "SYN-Arc & Volt", "total": "1,000"})
    with zipfile.ZipFile(io.BytesIO(a)) as z:
        infos = z.infolist()
        assert infos[0].filename == "[Content_Types].xml"
        assert {i.date_time for i in infos} == {(1980, 1, 1, 0, 0, 0)}
        body = z.read("word/document.xml").decode()
        core = z.read("docProps/core.xml").decode()
    assert "SYN-Arc &amp; Volt" in body
    assert "2000-01-01T00:00:00Z" in core


def test_docx_accepts_a_path(tmp_path: Path) -> None:
    path = tmp_path / "t.docx"
    path.write_bytes(_docx_template())
    assert render_docx(path, {"bidder": "B", "total": "1"}) == render_docx(
        path.read_bytes(), {"bidder": "B", "total": "1"}
    )


def _page_png() -> bytes:
    import cv2
    import numpy as np

    img = np.full((330, 255, 3), 255, np.uint8)
    for i in range(4):
        cv2.putText(img, f"SYN-{i} 480V", (10, 60 + 60 * i), cv2.FONT_HERSHEY_SIMPLEX, 0.8, 0, 2)
    ok, buf = cv2.imencode(".png", img)
    assert ok
    return buf.tobytes()


def test_scan_noise_is_byte_stable_per_seed() -> None:
    page = _page_png()
    a = scan_noise(page, seed=3)
    assert a.startswith(b"\x89PNG")
    assert a == scan_noise(page, seed=3)
    assert len({scan_noise(page, seed=s) for s in range(4)}) > 1


def test_scan_noise_leaves_global_rngs_untouched() -> None:
    import random

    import numpy as np

    random.seed(9)
    np.random.seed(9)
    expected = (random.random(), float(np.random.random()))
    random.seed(9)
    np.random.seed(9)
    scan_noise(_page_png(), seed=1)
    assert (random.random(), float(np.random.random())) == expected


def test_scan_noise_accepts_a_pdf_page() -> None:
    pdf = render_blocks([[Block(text="SYN-scan", x=72, y=700, font_size=14)]])
    a = scan_noise(pdf, seed=0)
    assert a.startswith(b"\x89PNG")
    assert a == scan_noise(pdf, seed=0)


def test_scan_noise_rejects_garbage() -> None:
    with pytest.raises(ValueError, match="image"):
        scan_noise(b"not an image", seed=0)


def test_scan_noise_writes_nothing_to_the_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    scan_noise(_page_png(), seed=2)
    assert list(tmp_path.iterdir()) == []
