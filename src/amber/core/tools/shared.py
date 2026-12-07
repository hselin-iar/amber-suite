"""Shared read-only tools (DOC3-overall §3.6; DOC2-overall §2.3 agentic core).

`read_page get_table search_doc ocr_page vlm_page get_finding convert_units calc cite
list_documents`. Each one is a thin wrapper over a scope-checked run handle (`ctx.docs`,
`ctx.findings`) or a pure core function (`core.domain.units`, the verifier's calc registry); none
writes. Targets are IDs; `cite` is the pass-1 evidence call.
"""

from __future__ import annotations

import base64
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from pydantic import Field

from amber.core.contract.base import OpenModel, StrictModel
from amber.core.contract.evidence import Evidence, Locator
from amber.core.contract.finding import Finding
from amber.core.contract.registries import DataClass, EvidenceSide
from amber.core.domain.units import convert
from amber.core.ingest.config import load_ingest_config
from amber.core.ingest.ocr import ocr_page as _ocr_page
from amber.core.ingest.render import render_page
from amber.core.ingest.vlm import VlmCaller
from amber.core.ingest.vlm import vlm_page as _vlm_page
from amber.core.tools.base import (
    Tool,
    ToolSet,
    attach_tool_image,
    has_tool_image_buffer,
    record_evidence,
    run_evidence,
)
from amber.core.verifier.registry import CALCS, CalcRegistry

if TYPE_CHECKING:
    from amber.core.specialist import RunContext

__all__ = [
    "SHARED_TOOL_NAMES",
    "CalcTool",
    "CiteTool",
    "ConvertUnitsTool",
    "GetFindingTool",
    "GetTableTool",
    "ListDocumentsTool",
    "OcrPageTool",
    "ReadPageTool",
    "SearchDocTool",
    "VlmPageTool",
    "shared_toolset",
]

SHARED_TOOL_NAMES = (
    "read_page",
    "get_table",
    "search_doc",
    "ocr_page",
    "vlm_page",
    "get_finding",
    "convert_units",
    "calc",
    "cite",
    "list_documents",
)


# --- result pieces ----------------------------------------------------------------------------


class PageText(OpenModel):
    document_id: str
    page: int
    route: str
    text: str
    table_ids: list[str]


class DocumentPageArgs(StrictModel):
    document_id: str
    page: int = Field(ge=1)


# --- list_documents ---------------------------------------------------------------------------


class ListDocumentsArgs(StrictModel):
    pass


class DocumentSummary(OpenModel):
    document_id: str
    doc_type: str
    version: str | None
    page_count: int | None


class ListDocumentsResult(OpenModel):
    documents: list[DocumentSummary]


class ListDocumentsTool(Tool[ListDocumentsArgs, ListDocumentsResult]):
    name = "list_documents"
    description = (
        "List the documents of this request (id, type, version, page count). "
        "Skip read_page and search_doc on documents whose page_count is null."
    )
    args_model = ListDocumentsArgs
    result_model = ListDocumentsResult

    async def run(self, args: ListDocumentsArgs, ctx: RunContext) -> ListDocumentsResult:
        docs: list[DocumentSummary] = []
        for document_id in ctx.request.document_ids:
            record = ctx.docs.document(document_id)
            if record.scope_id not in ctx.scope_ids:
                continue
            docs.append(
                DocumentSummary(
                    document_id=record.document_id,
                    doc_type=record.doc_type,
                    version=record.version,
                    page_count=record.page_count,
                )
            )
        return ListDocumentsResult(documents=docs)


# --- read_page, ocr_page, vlm_page ------------------------------------------------------------


def _page_text(page: Any) -> PageText:
    return PageText(
        document_id=page.document_id,
        page=page.page_no,
        route=page.route,
        text=page.text,
        table_ids=[t.table_id for t in page.tables],
    )


class ReadPageTool(Tool[DocumentPageArgs, PageText]):
    name = "read_page"
    description = "Read one page of a document by id and 1-based page number (routed text)."
    args_model = DocumentPageArgs
    result_model = PageText

    async def run(self, args: DocumentPageArgs, ctx: RunContext) -> PageText:
        self.check_document(ctx, args.document_id)
        return _page_text(ctx.docs.page(args.document_id, args.page))


class OcrPageTool(Tool[DocumentPageArgs, PageText]):
    name = "ocr_page"
    description = "OCR one page of a document (use when read_page returns little or no text)."
    args_model = DocumentPageArgs
    result_model = PageText

    def __init__(self, dpi: int | None = None) -> None:
        self._dpi = dpi

    @property
    def dpi(self) -> int:
        if self._dpi is None:
            self._dpi = load_ingest_config().ocr_dpi
        return self._dpi

    async def run(self, args: DocumentPageArgs, ctx: RunContext) -> PageText:
        self.check_document(ctx, args.document_id)
        page = ctx.docs.page(args.document_id, args.page)
        if page.route == "ocr":
            return _page_text(page)
        path = ctx.docs.open_original(args.document_id)
        forced = _ocr_page(
            path,
            args.document_id,
            args.page,
            width=page.width,
            height=page.height,
            rotation=page.rotation,
            dpi=self.dpi,
        )
        return _page_text(forced)


class VlmPageResult(PageText):
    available: bool
    reason: str | None = None


def _has_live_vision(ctx: RunContext) -> bool:
    llm: Any = getattr(ctx, "llm", None)
    if llm is None or not hasattr(llm, "runtime") or not hasattr(llm, "_models"):
        return False
    try:
        rt = llm.runtime("vlm")
        caps = llm._models.capabilities.get(rt.provider)  # pyright: ignore[reportPrivateUsage]
        return bool(caps and caps.vision)
    except Exception:
        return False


class VlmPageTool(Tool[DocumentPageArgs, VlmPageResult]):
    name = "vlm_page"
    description = (
        "Inspect one page or image document visually (returns extracted text and attaches "
        "the page PNG into the vision model's context)."
    )
    args_model = DocumentPageArgs
    result_model = VlmPageResult

    def __init__(self, caller: VlmCaller | None = None, dpi: int | None = None) -> None:
        self._caller = caller
        self._dpi = dpi

    async def run(self, args: DocumentPageArgs, ctx: RunContext) -> VlmPageResult:
        self.check_document(ctx, args.document_id)
        page = ctx.docs.page(args.document_id, args.page)
        if page.route == "vlm":
            try:
                path = ctx.docs.open_original(args.document_id)
                png = render_page(path, args.page, load_ingest_config().ui_dpi)
                b64 = base64.b64encode(png).decode("ascii")
                attach_tool_image(
                    f"data:image/png;base64,{b64}",
                    f"Visual page image for {args.document_id} page {args.page}.",
                )
            except Exception:
                pass
            return VlmPageResult(**_page_text(page).model_dump(), available=True)
        if self._caller is None:
            if has_tool_image_buffer() and _has_live_vision(ctx):
                try:
                    path = ctx.docs.open_original(args.document_id)
                except (FileNotFoundError, KeyError, NotImplementedError):
                    path = None
                if path is not None:
                    png = render_page(path, args.page, load_ingest_config().ui_dpi)
                    b64 = base64.b64encode(png).decode("ascii")
                    attach_tool_image(
                        f"data:image/png;base64,{b64}",
                        f"Visual page image for {args.document_id} page {args.page}.",
                    )
                    return VlmPageResult(**_page_text(page).model_dump(), available=True)
            return VlmPageResult(
                **_page_text(page).model_dump(),
                available=False,
                reason="the VLM route is not enabled for this deployment (ingest vlm_enabled)",
            )
        path = ctx.docs.open_original(args.document_id)
        forced = _vlm_page(
            path,
            args.document_id,
            args.page,
            self._caller,
            width=page.width,
            height=page.height,
            rotation=page.rotation,
            dpi=self._dpi if self._dpi is not None else load_ingest_config().ocr_dpi,
        )
        png = render_page(path, args.page, load_ingest_config().ui_dpi)
        b64 = base64.b64encode(png).decode("ascii")
        attach_tool_image(
            f"data:image/png;base64,{b64}",
            f"Visual page image for {args.document_id} page {args.page}.",
        )
        return VlmPageResult(**_page_text(forced).model_dump(), available=True)


# --- get_table --------------------------------------------------------------------------------


class GetTableArgs(StrictModel):
    document_id: str
    table_id: str


class GetTableResult(OpenModel):
    document_id: str
    table_id: str
    page: int
    header: list[str]
    rows: list[list[str]]


class GetTableTool(Tool[GetTableArgs, GetTableResult]):
    name = "get_table"
    description = "Read one table of a document by table id (header and rows as text)."
    args_model = GetTableArgs
    result_model = GetTableResult

    async def run(self, args: GetTableArgs, ctx: RunContext) -> GetTableResult:
        self.check_document(ctx, args.document_id)
        for table in ctx.docs.tables(args.document_id):
            if table.table_id == args.table_id:
                return GetTableResult(
                    document_id=args.document_id,
                    table_id=table.table_id,
                    page=table.page_no,
                    header=[c.text for c in table.header],
                    rows=[[c.text for c in row] for row in table.rows],
                )
        raise KeyError(f"{args.document_id!r} has no table {args.table_id!r}")


# --- search_doc -------------------------------------------------------------------------------


class SearchDocArgs(StrictModel):
    document_id: str
    query: str = Field(min_length=1, max_length=200)
    max_hits: int = Field(default=10, ge=1, le=50)


class SearchHit(OpenModel):
    page: int
    char_span: tuple[int, int]
    bbox: tuple[float, float, float, float] | None = None
    matched_text: str | None = None
    snippet: str


class SearchDocResult(OpenModel):
    document_id: str
    hits: list[SearchHit]


_SNIPPET = 60


class SearchDocTool(Tool[SearchDocArgs, SearchDocResult]):
    name = "search_doc"
    description = (
        "Find an exact phrase in a PDF document (case-insensitive); returns page, char_span, "
        "bbox, matched_text, and snippet. Search for the full phrase you want to cite."
    )
    args_model = SearchDocArgs
    result_model = SearchDocResult

    async def run(self, args: SearchDocArgs, ctx: RunContext) -> SearchDocResult:
        self.check_document(ctx, args.document_id)
        needle = args.query.casefold()
        hits: list[SearchHit] = []
        for page_no in range(1, ctx.docs.page_count(args.document_id) + 1):
            page = ctx.docs.page(args.document_id, page_no)
            text = page.text
            folded = text.casefold()
            start = folded.find(needle)
            while start != -1 and len(hits) < args.max_hits:
                end = start + len(needle)
                toks = [
                    t
                    for t in page.tokens
                    if t.char_span is not None and t.char_span[0] < end and t.char_span[1] > start
                ]
                spans = [t.char_span for t in toks if t.char_span is not None]
                span = (
                    (min(s[0] for s in spans), max(s[1] for s in spans)) if spans else (start, end)
                )
                boxes = [t.bbox for t in toks if t.bbox is not None]
                bbox = (
                    (
                        min(b[0] for b in boxes),
                        min(b[1] for b in boxes),
                        max(b[2] for b in boxes),
                        max(b[3] for b in boxes),
                    )
                    if boxes
                    else None
                )
                lo, hi = max(0, span[0] - _SNIPPET), min(len(text), span[1] + _SNIPPET)
                hits.append(
                    SearchHit(
                        page=page_no,
                        char_span=span,
                        bbox=bbox,
                        matched_text=text[span[0] : span[1]],
                        snippet=text[lo:hi],
                    )
                )
                start = folded.find(needle, end)
            if len(hits) >= args.max_hits:
                break
        return SearchDocResult(document_id=args.document_id, hits=hits)


# --- get_finding ------------------------------------------------------------------------------


class GetFindingArgs(StrictModel):
    finding_id: str


class GetFindingTool(Tool[GetFindingArgs, Finding]):
    name = "get_finding"
    description = "Read an upstream finding by id (allowlisted fields; prices only with access)."
    args_model = GetFindingArgs
    result_model = Finding

    async def run(self, args: GetFindingArgs, ctx: RunContext) -> Finding:
        return ctx.findings.get(args.finding_id)


# --- convert_units ----------------------------------------------------------------------------


class ConvertUnitsArgs(StrictModel):
    value: Decimal
    from_unit: str
    to_unit: str


class ConvertUnitsResult(OpenModel):
    value: Decimal
    unit: str


class ConvertUnitsTool(Tool[ConvertUnitsArgs, ConvertUnitsResult]):
    name = "convert_units"
    description = "Convert a quantity between units of the same dimension (exact decimal)."
    args_model = ConvertUnitsArgs
    result_model = ConvertUnitsResult

    async def run(self, args: ConvertUnitsArgs, ctx: RunContext) -> ConvertUnitsResult:
        return ConvertUnitsResult(
            value=convert(args.value, args.from_unit, args.to_unit), unit=args.to_unit
        )


# --- calc -------------------------------------------------------------------------------------


class CalcArgs(StrictModel):
    expr_id: str
    evidence_ids: list[str]
    params: dict[str, Any] = Field(default_factory=dict)


class CalcResult(OpenModel):
    expr_id: str
    version: str
    function: str
    value: Any


class CalcTool(Tool[CalcArgs, CalcResult]):
    name = "calc"
    description = (
        "Run a registered calculation over cited evidence ids (the model never does math)."
    )
    args_model = CalcArgs
    result_model = CalcResult

    def __init__(self, calcs: CalcRegistry = CALCS) -> None:
        self._calcs = calcs

    async def run(self, args: CalcArgs, ctx: RunContext) -> CalcResult:
        calc = self._calcs.get(args.expr_id)
        if calc is None:
            raise KeyError(f"no calculation registered as {args.expr_id!r}")
        inputs = [run_evidence(evidence_id) for evidence_id in args.evidence_ids]
        return CalcResult(
            expr_id=calc.expr_id,
            version=calc.version,
            function=calc.function_name,
            value=calc.fn(inputs, args.params),
        )


# --- cite (pass 1) ----------------------------------------------------------------------------


class CiteArgs(StrictModel):
    document_id: str
    locator: Locator
    quote: str | None = None
    claim_supported: str | None = None


class CiteTool(Tool[CiteArgs, Evidence]):
    name = "cite"
    description = (
        "Record evidence at a locator (pass 1); returns the evidence id for claims. "
        "Pass the exact page, char_span, and bbox=null (or exact bbox) from search_doc without "
        "changing char_span numbers, or pass table_id+row with bbox=null from get_table."
    )
    args_model = CiteArgs
    result_model = Evidence
    result_data_class = DataClass.INTERNAL

    async def run(self, args: CiteArgs, ctx: RunContext) -> Evidence:
        self.check_document(ctx, args.document_id)
        doc_type = ctx.docs.document(args.document_id).doc_type
        if doc_type in ("spec", "rfq", "requirement"):
            side: str | None = EvidenceSide.REQUIREMENT.value
        elif doc_type in (
            "submittal",
            "vendor_sheet",
            "datasheet",
            "nameplate",
            "certificate",
            "claim",
        ):
            side = EvidenceSide.CLAIM.value
        else:
            side = None
        # `side` is optional on the document reader: pass it only when the document type decides it.
        side_arg: dict[str, Any] = {} if side is None else {"side": side}
        evidence = ctx.docs.cite(
            args.document_id,
            args.locator,
            args.quote,
            **side_arg,
            claim_supported=args.claim_supported,
        )
        record_evidence(evidence)
        return evidence


# --- the shared set ---------------------------------------------------------------------------


def shared_toolset(*, vlm_caller: VlmCaller | None = None, calcs: CalcRegistry = CALCS) -> ToolSet:
    """The ten shared tools, in `SHARED_TOOL_NAMES` order."""
    tools: list[Tool[Any, Any]] = [
        ReadPageTool(),
        GetTableTool(),
        SearchDocTool(),
        OcrPageTool(),
        VlmPageTool(vlm_caller),
        GetFindingTool(),
        ConvertUnitsTool(),
        CalcTool(calcs),
        CiteTool(),
        ListDocumentsTool(),
    ]
    return ToolSet.of(*tools)
