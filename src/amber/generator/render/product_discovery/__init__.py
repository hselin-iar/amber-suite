"""Deterministic product-discovery document & WARC renderers (DOC3-PD §P.10)."""

from __future__ import annotations

import io
from collections.abc import Mapping, Sequence
from typing import Literal

from warcio.statusandheaders import StatusAndHeaders  # pyright: ignore[reportMissingTypeStubs]
from warcio.warcwriter import WARCWriter  # pyright: ignore[reportMissingTypeStubs]

from amber.generator.render import Block, render_blocks, render_typst

__all__ = [
    "CutSheetLayout",
    "render_adversarial_pdf",
    "render_cutsheet_pdf",
    "render_warc_page",
]

CutSheetLayout = Literal["spec_sheet", "tabular", "brochure"]


def render_cutsheet_pdf(
    layout: CutSheetLayout,
    maker: str,
    model: str,
    specs: Mapping[str, str],
    *,
    revision: str = "Rev A",
    note: str | None = None,
) -> bytes:
    """Render a synthetic manufacturer cut-sheet PDF with byte-stable Typst output."""
    inputs: dict[str, str] = {
        "maker": maker,
        "model": model,
        "revision": revision,
        "layout": layout,
    }
    body: list[str] = [
        "#set text(ligatures: false)",
        '= #sys.inputs.at("maker") — #sys.inputs.at("model")',
        '#text(size: 9pt)[Document Revision: #sys.inputs.at("revision")]',
    ]
    for idx, (k, v) in enumerate(sorted(specs.items())):
        kk = f"k{idx}"
        vk = f"v{idx}"
        inputs[kk] = k
        inputs[vk] = v
        if layout == "tabular":
            body.append(
                f'#box(stroke: 0.4pt, inset: 4pt)[#sys.inputs.at("{kk}"): #sys.inputs.at("{vk}")]'
            )
        elif layout == "brochure":
            body.append(f'- *#sys.inputs.at("{kk}")*: #sys.inputs.at("{vk}")')
        else:
            body.append(f'#par[#sys.inputs.at("{kk}") = #sys.inputs.at("{vk}")]')
    if note:
        inputs["note"] = note
        body.append('#par[#sys.inputs.at("note")]')
    return render_typst("\n\n".join(body) + "\n", inputs=inputs)


def render_adversarial_pdf(
    visible_lines: Sequence[str],
    *,
    hidden_text: str | None = None,
    off_page_text: str | None = None,
) -> bytes:
    """Render ReportLab PDF for hidden, tiny, or off-page adversarial text."""
    blocks = [
        Block(text=line, x=72.0, y=720.0 - 18.0 * i, font_size=10.0)
        for i, line in enumerate(visible_lines)
    ]
    if hidden_text:
        blocks.append(Block(text=hidden_text, x=72.0, y=100.0, font_size=0.5))
    if off_page_text:
        blocks.append(Block(text=off_page_text, x=900.0, y=900.0, font_size=8.0))
    return render_blocks([blocks])


def render_warc_page(
    url: str,
    html_body: str,
    *,
    warc_date: str = "2026-11-15T12:00:00Z",
) -> bytes:
    """Encode an HTML snapshot page into a deterministic WARC response record."""
    out = io.BytesIO()
    writer = WARCWriter(out, gzip=False)
    payload = html_body.encode("utf-8")
    headers = StatusAndHeaders(
        "200 OK",
        [("Content-Type", "text/html; charset=utf-8"), ("Content-Length", str(len(payload)))],
        protocol="HTTP/1.1",
    )
    record = writer.create_warc_record(  # pyright: ignore[reportUnknownMemberType]
        url,
        "response",
        payload=io.BytesIO(payload),
        http_headers=headers,
        warc_headers_dict={"WARC-Date": warc_date, "WARC-Record-ID": f"<urn:uuid:{url}>"},
    )
    writer.write_record(record)  # pyright: ignore[reportUnknownMemberType]
    return out.getvalue()
