"""Byte-stable Bid Leveling document renderers (DOC3-bid_leveling §P.10).

Provides Typst PDF, ReportLab coordinate-block PDF, prose letter PDF, scanned PNG
(via `scan_noise`), and Word DOCX renderers using synthetic `SYN-` names only.
"""

from __future__ import annotations

import io
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from xml.sax.saxutils import escape as xml_escape

from amber.generator.render.docx import render_docx
from amber.generator.render.reportlab_pdf import Block, render_blocks
from amber.generator.render.scan import scan_noise
from amber.generator.render.typst_pdf import render_typst

__all__ = [
    "QuoteLine",
    "render_bid_letter_pdf",
    "render_bid_quote_pdf",
    "render_docx_quote",
    "render_owner_estimate_pdf",
    "render_reportlab_bid_pdf",
    "render_scanned_quote_png",
    "render_spec_scope_pdf",
]


@dataclass(frozen=True, slots=True)
class QuoteLine:
    """Single priced or unpriced line rendered inside a synthetic vendor quote."""

    label: str
    amount_text: str | None = None
    note: str | None = None


def _typ_escape(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace("#", "\\#")
        .replace("$", "\\$")
        .replace("*", "\\*")
        .replace("_", "\\_")
        .replace("[", "\\[")
        .replace("]", "\\]")
    )


def render_spec_scope_pdf(
    *,
    doc_title: str,
    spec_section: str,
    package_id: str,
    lines: Sequence[str],
    superseded_ref: str | None = None,
) -> bytes:
    """Render a package specification, RFQ, or addendum PDF with clean single-line items."""
    body = [
        r"\# " + _typ_escape(doc_title),
        "",
        rf"\# Package: {_typ_escape(package_id)} | Section: {_typ_escape(spec_section)}",
        "",
    ]
    if superseded_ref:
        body.append(f"This addendum supersedes {_typ_escape(superseded_ref)}.")
        body.append("")
    for line in lines:
        body.append(_typ_escape(line))
        body.append("")
    return render_typst("\n".join(body))


def render_owner_estimate_pdf(
    *,
    package_id: str,
    estimate_class: str,
    lines: Sequence[tuple[str, str]],
    total_text: str,
) -> bytes:
    """Render a confidential owner estimate PDF matching baseline labels."""
    body = [
        f"= Owner Estimate ({_typ_escape(estimate_class)})",
        "",
        f"Package: {_typ_escape(package_id)}",
        "",
    ]
    for label, amount in lines:
        body.append(f"{_typ_escape(label)}: {_typ_escape(amount)}")
        body.append("")
    body.append(f"Total: {_typ_escape(total_text)}")
    return render_typst("\n".join(body))


def render_bid_quote_pdf(
    *,
    doc_id: str,
    vendor_name: str,
    bidder_id: str,
    currency: str,
    bid_date: str,
    valid_days: int | None,
    acknowledged_addenda: Sequence[int],
    delivery_line: str | None,
    lines: Sequence[QuoteLine],
    stated_total: str | None,
    clauses: Sequence[str],
    header_title: str = "Commercial Quote Schedule",
) -> bytes:
    """Render a multi-section vendor quote PDF via Typst."""
    body = [
        f"= {_typ_escape(header_title)}",
        "",
        f"Document ID: {_typ_escape(doc_id)} | Bidder: {_typ_escape(bidder_id)}",
        "",
        f"Vendor: {_typ_escape(vendor_name)}",
        "",
        f"Quote Date: {_typ_escape(bid_date)} | Currency: {_typ_escape(currency)}",
        "",
    ]
    if valid_days is not None:
        body.append(f"Proposal valid for {valid_days} days from quote date.")
        body.append("")
    if acknowledged_addenda:
        nums = ", ".join(f"Addendum #{n}" for n in acknowledged_addenda)
        body.append(f"Acknowledged: {_typ_escape(nums)}")
        body.append("")
    if delivery_line:
        body.append(f"Lead Time and Delivery: {_typ_escape(delivery_line)}")
        body.append("")
    for ln in lines:
        if ln.amount_text:
            text = f"{ln.label}: {ln.amount_text}"
        elif ln.note:
            text = f"{ln.label} — {ln.note}"
        else:
            text = ln.label
        body.append(_typ_escape(text))
        body.append("")
    if stated_total is not None:
        body.append(f"Stated Total: {_typ_escape(stated_total)}")
        body.append("")
    for cl in clauses:
        body.append(_typ_escape(cl))
        body.append("")
    return render_typst("\n".join(body))


def render_reportlab_bid_pdf(
    *,
    vendor_name: str,
    bidder_id: str,
    lines: Sequence[QuoteLine],
    stated_total: str | None,
    clauses: Sequence[str],
) -> bytes:
    """Render an alternate coordinate-positioned ReportLab bid PDF for layout diversity."""
    blocks: list[Block] = [
        Block(text=f"Proposal — {bidder_id}", x=72, y=740, font_size=13),
        Block(text=f"Vendor: {vendor_name}", x=72, y=718, font_size=10),
    ]
    y = 690
    for ln in lines:
        row_text = f"{ln.label}: {ln.amount_text}" if ln.amount_text else ln.label
        blocks.append(Block(text=row_text, x=72, y=y, font_size=10))
        y -= 18
    if stated_total is not None:
        blocks.append(Block(text=f"Stated Total: {stated_total}", x=72, y=y, font_size=10))
        y -= 20
    for cl in clauses:
        blocks.append(Block(text=cl, x=72, y=y, font_size=9))
        y -= 16
    return render_blocks([blocks])


def render_bid_letter_pdf(
    *,
    doc_id: str,
    vendor_name: str,
    bidder_id: str,
    bid_date: str,
    paragraphs: Sequence[str],
) -> bytes:
    """Render a prose-only bid / qualification / clarification letter PDF."""
    body = [
        "= Clarification and Commercial Letter",
        "",
        f"Document ID: {_typ_escape(doc_id)} | Bidder: {_typ_escape(bidder_id)}",
        "",
        f"Vendor: {_typ_escape(vendor_name)} | Date: {_typ_escape(bid_date)}",
        "",
    ]
    for para in paragraphs:
        body.append(_typ_escape(para))
        body.append("")
    return render_typst("\n".join(body))


def render_scanned_quote_png(
    *,
    seed: int,
    vendor_name: str,
    bidder_id: str,
    lines: Sequence[QuoteLine],
    stated_total: str | None,
    clauses: Sequence[str],
) -> bytes:
    """Render a scanned PNG attachment via `reportlab_pdf` + seeded `augraphy.scan_noise`."""
    pdf_bytes = render_reportlab_bid_pdf(
        vendor_name=vendor_name,
        bidder_id=bidder_id,
        lines=lines,
        stated_total=stated_total,
        clauses=clauses,
    )
    return scan_noise(pdf_bytes, seed)


def _minimal_docx_template(paragraphs: Sequence[str]) -> bytes:
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>'
        "</Relationships>"
    )
    p_xml = "".join(f"<w:p><w:r><w:t>{xml_escape(p)}</w:t></w:r></w:p>" for p in paragraphs)
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{p_xml}</w:body>"
        "</w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types.encode("utf-8"))
        zf.writestr("_rels/.rels", rels.encode("utf-8"))
        zf.writestr("word/document.xml", doc_xml.encode("utf-8"))
    return buf.getvalue()


def render_docx_quote(
    *,
    vendor_name: str,
    bidder_id: str,
    lines: Sequence[QuoteLine],
    clauses: Sequence[str],
) -> bytes:
    """Render a byte-stable Word `.docx` quote via `render_docx`."""
    paragraphs = [
        f"Proposal — {bidder_id}",
        f"Vendor: {vendor_name}",
        *[f"{ln.label}: {ln.amount_text}" if ln.amount_text else ln.label for ln in lines],
        *clauses,
    ]
    template = _minimal_docx_template(paragraphs)
    return render_docx(template, {})
