"""register_document: hash, store and record a document (DOC3-overall §3.3).

Idempotent per sha256 (`document_version_hash`): registering the same bytes again returns the
existing record and writes nothing. Provenance is stored as a plain mapping on the record.
"""

from __future__ import annotations

import hashlib
import io
import re
from pathlib import Path
from typing import Any, Literal

import pdfplumber
import pypdfium2 as pdfium  # pyright: ignore[reportMissingTypeStubs]
import pypdfium2.raw as pdfium_c  # pyright: ignore[reportMissingTypeStubs]
from PIL import Image, ImageOps

from amber.core.contract.base import StrictModel
from amber.core.contract.ids import digest26
from amber.core.ingest.models import DocumentRecord
from amber.core.ingest.repo import DocumentRepoPort, OriginalStore
from amber.core.ingest.tabular import tabular_reader_for

__all__ = [
    "DocumentEncrypted",
    "DocumentUnreadable",
    "Provenance",
    "image_media_type",
    "image_size",
    "is_image",
    "is_pdf",
    "pdf_page_count",
    "register_document",
]


MAX_IMAGE_PIXELS = 64_000_000
"""Decode cap (memory safety): above a 600 dpi letter scan and a 48 MP photo."""


class DocumentEncrypted(Exception):
    """The PDF needs a password. The caller maps this to DOCUMENT_MISSING plus an open item
    asking for an unlocked copy (DOC3-overall §3.3 error handling)."""


class DocumentUnreadable(ValueError):
    """An image that does not decode, or is too large to decode."""


class Provenance(StrictModel):
    origin: Literal["synthetic", "public", "user"]
    generator_version: str | None = None
    seed: int | None = None
    source_url: str | None = None
    licence_tier: str | None = None


def is_pdf(data: bytes) -> bool:
    return data[:1024].lstrip().startswith(b"%PDF-")


def image_media_type(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return None


def is_image(data: bytes) -> bool:
    return image_media_type(data) is not None


def image_size(data: bytes | Path) -> tuple[int, int]:
    """`(width_px, height_px)` of an image as displayed (EXIF orientation applied)."""
    with Image.open(data if isinstance(data, Path) else io.BytesIO(data)) as im:
        width, height = im.size
        return (height, width) if im.getexif().get(0x0112) in (5, 6, 7, 8) else (width, height)


def _check_image(data: bytes) -> None:
    """Refuse an image that is too large or does not decode (the size is read from the header,
    before any pixel is decoded)."""
    try:
        with Image.open(io.BytesIO(data)) as im:
            if im.width * im.height > MAX_IMAGE_PIXELS:
                raise DocumentUnreadable(f"image is over {MAX_IMAGE_PIXELS} pixels")
            im.load()
    except DocumentUnreadable:
        raise
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as error:
        raise DocumentUnreadable(f"image does not decode: {error}") from error


def pdf_page_count(data: bytes | Path) -> int:
    """Page count via pdfium; DocumentEncrypted when a password is required."""
    try:
        document = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as error:
        if getattr(error, "err_code", None) == pdfium_c.FPDF_ERR_PASSWORD:
            raise DocumentEncrypted("PDF requires a password") from error
        raise
    try:
        return len(document)
    finally:
        document.close()


def register_document(
    repo: DocumentRepoPort,
    originals: OriginalStore,
    *,
    scope_id: str,
    data: bytes | Path,
    doc_type: str,
    provenance: Provenance,
    version: str | None = None,
    document_id: str | None = None,
    page_count: int | None = None,
) -> DocumentRecord:
    raw = data.read_bytes() if isinstance(data, Path) else data
    sha256 = hashlib.sha256(raw).hexdigest()
    existing = repo.by_hash(sha256)
    if existing is not None:
        return existing
    if is_pdf(raw):
        page_count = pdf_page_count(raw)
    elif is_image(raw):
        _check_image(raw)
        page_count = 1
    _, stored = originals.put(raw)
    reader = tabular_reader_for(doc_type)
    if reader is not None and page_count is None:
        page_count = len(reader.read_tables(stored))
    record = DocumentRecord(
        document_id=document_id or "DOC-" + digest26({"sha256": sha256}),
        scope_id=scope_id,
        doc_type=doc_type,
        version=version,
        document_version_hash=sha256,
        path=str(stored),
        page_count=page_count,
        provenance=provenance.model_dump(mode="json"),
    )
    repo.add(record)
    return record


def _extract_upload_sample_text(data: bytes) -> str:
    """Best-effort fast text peek from pages 1-2 of a PDF or OCR of an image for doc_type."""
    if is_pdf(data):
        parts: list[str] = []
        try:
            with pdfplumber.open(io.BytesIO(data)) as pdf:
                for page in pdf.pages[:2]:
                    txt = page.extract_text() or ""
                    if txt:
                        parts.append(txt)
        except Exception:
            pass
        joined = "\n".join(parts).strip()
        if len(joined) >= 20:
            return joined[:6000]
        try:
            import pytesseract  # pyright: ignore[reportMissingTypeStubs]

            doc = pdfium.PdfDocument(data)
            try:
                if len(doc) >= 1:
                    page0: Any = doc[0]
                    bitmap: Any = page0.render(scale=150 / 72)
                    pil_im: Any = bitmap.to_pil()
                    ocr = str(pytesseract.image_to_string(pil_im) or "")  # pyright: ignore[reportUnknownMemberType]
                    if ocr.strip():
                        return ocr.strip()[:6000]
            finally:
                doc.close()
        except Exception:
            pass
        return joined[:6000]
    if is_image(data):
        try:
            import pytesseract  # pyright: ignore[reportMissingTypeStubs]

            with Image.open(io.BytesIO(data)) as im:
                _check_image(data)
                upright: Any = ImageOps.exif_transpose(im).convert("RGB")
                ocr = str(pytesseract.image_to_string(upright) or "")  # pyright: ignore[reportUnknownMemberType]
                return ocr.strip()[:4000]
        except Exception:
            return ""
    return data[:8192].decode("utf-8", errors="ignore")


_QUOTE_NAME = r"quotes?|quotation|proposal|bid|pricing"
_SPEC_NAME = r"specs?|specifications?|rfq|ufgs"


def classify_uploaded_document(data: bytes, *, filename: str | None = None) -> str:
    """Classify an upload as spec, vendor_sheet, nameplate, quote, schedule, or submittal."""
    name = (filename or "").casefold()
    ext = Path(name).suffix
    if ext in {".xer", ".mpp"} or (
        ext == ".xml" and (b"<Project" in data[:4096] or b"<Activities" in data[:4096])
    ):
        return "schedule"

    sample = _extract_upload_sample_text(data)
    text = f"{name}\n{sample}".casefold()
    # whole words of the file name: `_` and `-` separate them, so "voltage" is not "tag"
    words = " ".join(re.split(r"[^a-z0-9]+", Path(name).stem))

    def named(pattern: str) -> bool:
        return re.search(rf"\b(?:{pattern})\b", words) is not None

    if is_image(data):
        if named(_QUOTE_NAME):
            return "quote"
        if named(_SPEC_NAME):
            return "spec"
        if named(r"data ?sheets?|vendor sheet|cut ?sheet"):
            return "vendor_sheet"
        if any(
            k in text
            for k in ("quotation", "unit price", "lump sum", "total price", "payment terms")
        ):
            return "quote"
        return "nameplate"

    # Structure beats vocabulary: a specification or an RFQ names the vendor's data and prices
    # it asks for, so word counts alone would call it a vendor sheet or a quote.
    if not named(_QUOTE_NAME):
        parts = len(set(re.findall(r"(?m)^\s*part\s+([123])\b", text)))
        section = re.search(r"\bsection\s+\d{2}\s?\d{2}\s?\d{2}\b", text)
        csi = re.search(r"\bshall\b", text) and (parts >= 2 or (parts and section))
        rfq = named("rfq") or re.search(
            r"(?m)^\s*request\s+for\s+(?:quotation|quote|proposal)\b(?!\s*(?:ref|no\b|number|#))",
            text,
        )
        if csi or rfq:
            return "spec"

    scores: dict[str, int] = {
        "quote": 0,
        "spec": 0,
        "vendor_sheet": 0,
        "nameplate": 0,
        "schedule": 0,
    }

    quote_patterns = (
        r"\bquotation\b",
        r"\bquote\s*(?:#|no\.?|number|:)",
        r"\bcommercial\s+proposal\b",
        r"\bbid\s+proposal\b",
        r"\bunit\s+price\b",
        r"\btotal\s+price\b",
        r"\blump\s+sum\b",
        r"\bgrand\s+total\b",
        r"\bsubtotal\b",
        r"\bpayment\s+terms\b",
        r"\bvalid(?:ity)?\s+(?:for|until|period)\b",
        r"\bf\.?o\.?b\.?\b",
        r"\bex\s*works\b",
        r"\bincoterms\b",
        r"\bprice\s+schedule\b",
        r"\bprepared\s+for\b",
        r"\badder\b",
        r"\bdeduct\b",
    )
    for pat in quote_patterns:
        if re.search(pat, text):
            scores["quote"] += 3
    if re.search(r"(?:\$\s*\d|\bUSD\s*\d)", text):
        scores["quote"] += 2
    if named(_QUOTE_NAME):
        scores["quote"] += 5

    spec_patterns = (
        r"\bsection\s+\d{2}\s+\d{2}\s+\d{2}\b",
        r"\bpart\s+1\s*[-\u2013\u2014:]\s*general\b",
        r"\bpart\s+2\s*[-\u2013\u2014:]\s*products\b",
        r"\bpart\s+3\s*[-\u2013\u2014:]\s*execution\b",
        r"\bufgs\b",
        r"\bmasterformat\b",
        r"\bbasis\s+of\s+design\b",
        r"\brequest\s+for\s+quotation\b",
        r"\bshall\s+(?:provide|conform|comply|meet|be\s+furnished)\b",
        r"\bsubmittals\s+required\b",
        r"\bdesign\s+professional\b",
        r"\btechnical\s+specification\b",
        r"\bproject\s+specification\b",
    )
    for pat in spec_patterns:
        if re.search(pat, text):
            scores["spec"] += 3
    if named(_SPEC_NAME):
        scores["spec"] += 5

    vendor_patterns = (
        r"\bdata\s*sheet\b",
        r"\bcut\s*sheet\b",
        r"\bproduct\s+data\b",
        r"\btechnical\s+data\b",
        r"\bspecification\s+sheet\b",
        r"\bperformance\s+data\b",
        r"\belectrical\s+(?:ratings|data)\b",
        r"\bfuel\s+consumption\b",
        r"\bsound\s+(?:level|pressure|power|data)\b",
        r"\bdimensions?\s+and\s+weight\b",
        r"\bstandby\s+rating\b",
        r"\bprime\s+rating\b",
        r"\bul\s*2200\b",
        r"\bepa\s+tier\b",
    )
    for pat in vendor_patterns:
        if re.search(pat, text):
            scores["vendor_sheet"] += 3
    if named(r"data ?sheets?|vendor|cut ?sheet|sheet"):
        scores["vendor_sheet"] += 5

    nameplate_patterns = (
        r"\bname\s*plate\b",
        r"\brating\s+plate\b",
        r"\bserial\s*(?:no\.?|number)\b",
        r"\bs/n\b",
    )
    for pat in nameplate_patterns:
        if re.search(pat, text):
            scores["nameplate"] += 3
    if named(r"name ?plates?|plate|tag"):
        scores["nameplate"] += 5

    schedule_patterns = (
        r"\bactivity\s+id\b",
        r"\bearly\s+start\b",
        r"\btotal\s+float\b",
        r"\bcritical\s+path\b",
        r"\bbaseline\s+schedule\b",
    )
    for pat in schedule_patterns:
        if re.search(pat, text):
            scores["schedule"] += 3
    if named("schedules?"):
        scores["schedule"] += 5

    best_kind, best_score = max(scores.items(), key=lambda kv: kv[1])
    return best_kind if best_score >= 3 else "submittal"
