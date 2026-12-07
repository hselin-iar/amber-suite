"""PDF to pages, tokens, tables; OCR and VLM routes; stitcher; hidden text (DOC3-overall §3.3)."""

from amber.core.ingest.config import (
    DEFAULT_CONFIG_PATH,
    IngestConfig,
    IngestConfigError,
    load_ingest_config,
    load_ingest_values,
)
from amber.core.ingest.docling_route import DoclingUnavailable
from amber.core.ingest.models import (
    BBox,
    Cell,
    DocumentRecord,
    IngestIssue,
    PageData,
    Route,
    TableData,
    Token,
)
from amber.core.ingest.pages import document_tables, is_money, parse_page, scan_issues
from amber.core.ingest.register import (
    DocumentEncrypted,
    DocumentUnreadable,
    Provenance,
    classify_uploaded_document,
    image_media_type,
    is_image,
    is_pdf,
    register_document,
)
from amber.core.ingest.render import crop_region, render_page
from amber.core.ingest.repo import DocumentRepoPort, InMemoryDocumentRepo, OriginalStore
from amber.core.ingest.router import choose, garbled_ratio
from amber.core.ingest.stitch import stitch_tables
from amber.core.ingest.tabular import (
    TabularReader,
    VirtualTable,
    register_tabular_reader,
    tabular_reader_for,
)
from amber.core.ingest.vlm import VlmCaller, VlmWord
from amber.core.ingest.web import WebRecordError, register_web_document, web_page

__all__ = [
    "DEFAULT_CONFIG_PATH",
    "BBox",
    "Cell",
    "DoclingUnavailable",
    "DocumentEncrypted",
    "DocumentRecord",
    "DocumentRepoPort",
    "DocumentUnreadable",
    "InMemoryDocumentRepo",
    "IngestConfig",
    "IngestConfigError",
    "IngestIssue",
    "OriginalStore",
    "PageData",
    "Provenance",
    "Route",
    "TableData",
    "TabularReader",
    "Token",
    "VirtualTable",
    "VlmCaller",
    "VlmWord",
    "WebRecordError",
    "choose",
    "classify_uploaded_document",
    "crop_region",
    "document_tables",
    "garbled_ratio",
    "image_media_type",
    "is_image",
    "is_money",
    "is_pdf",
    "load_ingest_config",
    "load_ingest_values",
    "parse_page",
    "register_document",
    "register_tabular_reader",
    "register_web_document",
    "render_page",
    "scan_issues",
    "stitch_tables",
    "tabular_reader_for",
    "web_page",
]
