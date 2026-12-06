"""Deterministic quote document renderers (PDF, email text, scanned/adversarial ReportLab)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from amber.generator.render import Block, render_blocks, render_typst

__all__ = ["QuoteFormat", "render_quote"]

QuoteFormat = Literal["typst_pdf", "email_txt", "scanned_pdf", "letter_table_pdf", "hidden_pdf"]


def render_quote(
    fmt: QuoteFormat,
    *,
    quote_id: str,
    vendor: str,
    equipment_label: str,
    lead_phrase: str,
    quote_date: str,
    valid_until: str,
    lines: Sequence[str] = (),
) -> tuple[str, str, bytes]:
    """Render synthetic quote document returning `(file_name, media_type, content)`."""
    if fmt == "email_txt":
        body = "\n".join(
            [
                f"From: quoting@{vendor.lower().replace(' ', '-')}.syn",
                f"Subject: Quote {quote_id} - {equipment_label}",
                f"Date: {quote_date}",
                "",
                f"Estimated lead time: {lead_phrase}.",
                f"Quote valid until: {valid_until}.",
                *lines,
                "",
            ]
        )
        return f"quote_{quote_id.lower()}.txt", "text/plain", body.encode("utf-8")

    if fmt in {"scanned_pdf", "hidden_pdf"}:
        blocks = [
            Block(text=f"Vendor Quote {quote_id} ({vendor})", x=72, y=730, font_size=12),
            Block(text=f"Item: {equipment_label}", x=72, y=706, font_size=10),
            Block(text=f"Lead Time: {lead_phrase}", x=72, y=686, font_size=10),
            Block(
                text=f"Quote Date: {quote_date}  Valid Until: {valid_until}",
                x=72,
                y=666,
                font_size=10,
            ),
        ]
        for idx, line in enumerate(lines):
            font_sz = 0.5 if fmt == "hidden_pdf" and idx == len(lines) - 1 else 10.0
            blocks.append(Block(text=line, x=72, y=640 - 18 * idx, font_size=font_sz))
        return f"quote_{quote_id.lower()}.pdf", "application/pdf", render_blocks([blocks])

    inputs: dict[str, str] = {
        "qid": quote_id,
        "vendor": vendor,
        "item": equipment_label,
        "lead": lead_phrase,
        "qdate": quote_date,
        "vuntil": valid_until,
    }
    heading = "Proposal Cover Letter Table" if fmt == "letter_table_pdf" else "Manufacturer Quote"
    body_lines = [
        "#set text(ligatures: false)",
        f'= {heading} — #sys.inputs.at("qid")',
        '#par[*Vendor*: #sys.inputs.at("vendor")]',
        '#par[*Equipment*: #sys.inputs.at("item")]',
        '#par[*Lead Time*: #sys.inputs.at("lead")]',
        '#par[*Quote Date*: #sys.inputs.at("qdate") | *Valid Until*: #sys.inputs.at("vuntil")]',
    ]
    for idx, line in enumerate(lines):
        key = f"extra{idx}"
        inputs[key] = line
        body_lines.append(f'#par[#sys.inputs.at("{key}")]')
    return (
        f"quote_{quote_id.lower()}.pdf",
        "application/pdf",
        render_typst("\n\n".join(body_lines) + "\n", inputs=inputs),
    )
