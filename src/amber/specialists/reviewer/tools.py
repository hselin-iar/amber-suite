"""The reviewer's agent-visible ToolSet (DOC3-RC §P.3.7): six read-only tools over one item.

`build_toolset(session, rubric)` binds the tools to one `ReviewItem`: every `document_id` /
`finding_id` / `table_id` is checked against the item (its targets, the documents and tables its
spans cite, and cited pages +- the item's `window`). A refused call answers
`{error: "OUT_OF_ITEM_SCOPE"}` or `{error: "PAGE_OUTSIDE_WINDOW"}`; `ToolSet.call` has already
charged it, so a refusal costs budget (E13, E14). IDs only: no tool takes a target from text.

No rule logic lives here: `submit_verdict` validates the call and maps answers through
`rubric.map_answers`; finding types, severity and confidence are `post_core`'s. `quote_span` mints
the reviewer's own evidence (`side=reviewer`) through `ctx.docs.cite` and runs V1-V2 through
`ctx.verifier` at once; only a verified quote enters the unit's evidence ledger.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any, ClassVar

from pydantic import Field

from amber.core.contract.base import OpenModel, StrictModel
from amber.core.contract.evidence import Locator
from amber.core.contract.registries import EvidenceSide
from amber.core.contract.tasks.reviewer import CheckKind, RubricItemId, StatementAnswer, Verdict
from amber.core.evidence import EvidenceError
from amber.core.tools import Tool, ToolSet, record_evidence
from amber.specialists.reviewer import ids
from amber.specialists.reviewer.domain.spans import (
    CHARS_PER_TOKEN,
    cited_pages,
    datamark,
    datamark_claim,
    trim_spans,
    trim_text,
)
from amber.specialists.reviewer.domain.units import Incompatible
from amber.specialists.reviewer.domain.units import convert as convert_units
from amber.specialists.reviewer.models import ItemSession, Span, Submitted
from amber.specialists.reviewer.rubric import Rubric

if TYPE_CHECKING:
    from amber.core.specialist import RunContext

__all__ = [
    "ConvertArgs",
    "ConvertResult",
    "FindingArgs",
    "FindingResult",
    "PageArgs",
    "PageResult",
    "QuoteArgs",
    "QuoteResult",
    "SubmitArgs",
    "SubmitResult",
    "TableArgs",
    "TableResult",
    "build_toolset",
    "item_brief",
    "start_trial",
    "statement_lines",
    "submit",
]


# --- args and results ---------------------------------------------------------------------------


class PageArgs(StrictModel):
    document_id: str
    page_no: int = Field(ge=1)


class PageResult(OpenModel):
    document_id: str
    page_no: int
    text: str = ""
    table_ids: list[str] = Field(default_factory=lambda: list[str]())
    error: str | None = None


class TableArgs(StrictModel):
    document_id: str
    table_id: str


class TableResult(OpenModel):
    document_id: str
    table_id: str
    header: list[str] = Field(default_factory=lambda: list[str]())
    rows: list[list[str]] = Field(default_factory=lambda: list[list[str]]())
    error: str | None = None


class FindingArgs(StrictModel):
    finding_id: str


class FindingResult(OpenModel):
    """The item as the model may see it: claim(s), datamarked spans and the statements."""

    finding_id: str
    item_id: str = ""
    check_kind: str = ""
    type: str = ""
    statement: str = ""
    values: list[dict[str, Any]] = Field(default_factory=lambda: list[dict[str, Any]]())
    document_ids: list[str] = Field(default_factory=lambda: list[str]())
    table_ids: list[str] = Field(default_factory=lambda: list[str]())
    brief: str = ""
    """The datamarked CLAIM / MEMO and SPAN blocks, then the STATEMENTS lines."""
    error: str | None = None


class ConvertArgs(StrictModel):
    value: str
    from_unit: str
    to_unit: str


class ConvertResult(OpenModel):
    value: str | None = None
    unit: str | None = None
    error: str | None = None


class QuoteArgs(StrictModel):
    document_id: str
    page_no: int = Field(ge=1)
    quote: str = Field(min_length=1, max_length=2000)


class QuoteResult(OpenModel):
    evidence_id: str | None = None
    error: str | None = None


class SubmitArgs(StrictModel):
    """No `verdict` argument: the model answers statements, code maps (D-3)."""

    target_finding_id: str
    check_kind: CheckKind
    answers: dict[RubricItemId, StatementAnswer]
    evidence_ids: list[str] = Field(default_factory=lambda: list[str](), max_length=10)
    rationale: str = Field(max_length=2000)


class SubmitResult(OpenModel):
    verdict: Verdict | None = None
    rubric_item: str | None = None
    error: str | None = None


# --- shared text --------------------------------------------------------------------------------


def statement_lines(rubric: Rubric, kind: CheckKind) -> str:
    return "\n".join(f"{i}: {text}" for i, text in rubric.statements_for(kind))


def item_brief(session: ItemSession, rubric: Rubric, *, order: list[Any] | None = None) -> str:
    """CLAIM/MEMO blocks, then the spans (in `order` if given, trimmed to the item's private span
    budget; the reviewer's own evidence id replaces the producer's once `quote_span` minted it),
    then the statements."""
    item = session.item
    blocks: list[str] = []
    if item.memo_line_id is not None and item.memo_text is not None:
        from amber.specialists.reviewer.domain.spans import datamark_memo

        blocks.append(datamark_memo(item.memo_line_id, item.memo_text))
    for i, t in enumerate(item.targets):
        side = "single"
        if item.check_kind == "pairwise" and len(item.targets) == 2:
            side = "left" if i == 0 else "right"
        blocks.append(datamark_claim(t, side=side))  # type: ignore[arg-type]
    shown_spans = list(order) if order is not None else item.spans
    if item.span_tokens is not None:
        shown_spans = _brief_spans(session, shown_spans)  # private: span budget per trial
    for span in shown_spans:
        own = session.minted_for.get(span.evidence_id)
        shown = span if own is None else span.model_copy(update={"evidence_id": own})
        blocks.append(datamark(shown))
    blocks.append("STATEMENTS:\n" + statement_lines(rubric, item.check_kind))
    return "\n".join(blocks)


# --- private span budget per trial ---------------------------------------------------------------


def start_trial(session: ItemSession) -> None:
    """A new trial (the RC-17 second trial): the item's span budget is whole again."""
    session.span_left = None
    session.brief_spans = None


def _span_left(session: ItemSession) -> int:
    tokens = session.item.span_tokens
    assert tokens is not None
    if session.span_left is None:
        session.span_left = tokens
    return session.span_left


def _draw(session: ItemSession, chars: int) -> None:
    session.span_left = max(0, _span_left(session) - -(-chars // CHARS_PER_TOKEN))


def _brief_spans(session: ItemSession, spans: list[Span]) -> list[Span]:
    """The trial's brief spans, trimmed to what is left of its span budget; drawn once per trial
    (a later brief in the same trial shows the same spans and draws nothing)."""
    if session.brief_spans is None:
        kept = trim_spans(spans, _span_left(session))
        session.brief_spans = kept
        _draw(session, sum(len(s.quote) for s in kept))
    return session.brief_spans


# --- the tools ----------------------------------------------------------------------------------


class _ItemTool[A: StrictModel, R: OpenModel](Tool[A, R]):
    def __init__(self, session: ItemSession, rubric: Rubric) -> None:
        self.session = session
        self.rubric = rubric

    def _documents(self) -> set[str]:
        return {s.document_id for s in self.session.item.spans}

    def _page_allowed(self, document_id: str, page_no: int, *, window: int) -> str | None:
        pages = cited_pages(self.session.item.spans).get(document_id)
        if pages is None:
            return ids.OUT_OF_ITEM_SCOPE
        if all(abs(page_no - p) > window for p in pages):
            return ids.PAGE_OUTSIDE_WINDOW
        return None

    def refuse(self) -> None:
        self.session.refusals += 1


class ReadPage(_ItemTool[PageArgs, PageResult]):
    name: ClassVar[str] = ids.T_READ_PAGE
    description: ClassVar[str] = (
        "Re-open a page the item's spans cite (or a neighbouring page the item allows), by "
        "document id and 1-based page number. Returns the page text and its table ids."
    )
    args_model = PageArgs
    result_model = PageResult

    async def run(self, args: PageArgs, ctx: RunContext) -> PageResult:
        refused = self._page_allowed(
            args.document_id, args.page_no, window=self.session.item.window
        )
        if refused is not None:
            self.refuse()
            return PageResult(document_id=args.document_id, page_no=args.page_no, error=refused)
        self.check_document(ctx, args.document_id)
        page = ctx.docs.page(args.document_id, args.page_no)
        text = page.text
        if self.session.item.span_tokens is not None:
            text = trim_text(text, _span_left(self.session))  # what is left of this trial's
            _draw(self.session, len(text))
        return PageResult(
            document_id=args.document_id,
            page_no=args.page_no,
            text=text,
            table_ids=[t.table_id for t in page.tables],
        )


class GetTable(_ItemTool[TableArgs, TableResult]):
    name: ClassVar[str] = ids.T_GET_TABLE
    description: ClassVar[str] = (
        "Read a table a span of this item cites, by document id and table id (header and rows)."
    )
    args_model = TableArgs
    result_model = TableResult

    async def run(self, args: TableArgs, ctx: RunContext) -> TableResult:
        cited = {(s.document_id, s.table_id) for s in self.session.item.spans if s.table_id}
        if (args.document_id, args.table_id) not in cited:
            self.refuse()
            return TableResult(
                document_id=args.document_id, table_id=args.table_id, error=ids.OUT_OF_ITEM_SCOPE
            )
        self.check_document(ctx, args.document_id)
        for table in ctx.docs.tables(args.document_id):
            if table.table_id == args.table_id:
                return TableResult(
                    document_id=args.document_id,
                    table_id=args.table_id,
                    header=[_cell(c) for c in table.header],
                    rows=[[_cell(c) for c in r] for r in table.rows],
                )
        raise LookupError(f"table {args.table_id} not found in {args.document_id}")


class GetFinding(_ItemTool[FindingArgs, FindingResult]):
    name: ClassVar[str] = ids.T_GET_FINDING
    description: ClassVar[str] = (
        "Read a finding of this item by id: its claim, values, the datamarked spans it cites "
        "and the statements to answer. Call it first."
    )
    args_model = FindingArgs
    result_model = FindingResult

    async def run(self, args: FindingArgs, ctx: RunContext) -> FindingResult:
        item = self.session.item
        target = next((t for t in item.targets if t.finding_id == args.finding_id), None)
        if target is None:
            self.refuse()
            return FindingResult(finding_id=args.finding_id, error=ids.OUT_OF_ITEM_SCOPE)
        return FindingResult(
            finding_id=target.finding_id,
            item_id=item.item_id,
            check_kind=item.check_kind,
            type=target.type,
            statement=target.statement,
            values=[
                v.model_dump(mode="json", include={"field", "value", "unit"}) for v in target.values
            ],
            document_ids=sorted(self._documents()),
            table_ids=sorted({s.table_id for s in item.spans if s.table_id}),
            brief=item_brief(self.session, self.rubric),
        )


class ConvertUnits(_ItemTool[ConvertArgs, ConvertResult]):
    name: ClassVar[str] = ids.T_CONVERT_UNITS
    description: ClassVar[str] = (
        "Convert a quantity between units (value as a decimal string). Answers "
        "INCOMPATIBLE_QUANTITY when the units measure different things."
    )
    args_model = ConvertArgs
    result_model = ConvertResult

    async def run(self, args: ConvertArgs, ctx: RunContext) -> ConvertResult:
        try:
            value = Decimal(args.value)
        except InvalidOperation:
            return ConvertResult(error="NOT_A_NUMBER")
        out = convert_units(value, args.from_unit, args.to_unit)
        if isinstance(out, Incompatible):
            self.session.incompatible = True
            return ConvertResult(error=ids.INCOMPATIBLE_QUANTITY)
        return ConvertResult(value=format(out.value, "f"), unit=out.unit)


def _span_of(ctx: RunContext, document_id: str, page_no: int, quote: str) -> tuple[int, int] | None:
    """Where the quoted words sit on the page, widened to whole tokens; None when they are not
    there."""
    words = quote.split()
    if not words:
        return None
    page = ctx.docs.page(document_id, page_no)
    found = re.search(r"\s+".join(re.escape(w) for w in words), page.text)
    if found is None:
        return None
    start, end = found.span()
    spans = [t.char_span for t in page.tokens if t.char_span is not None]
    if not spans:
        return (start, end)
    covering = [(a, b) for a, b in spans if a < end and b > start]
    if not covering:
        return None
    return (min(a for a, _ in covering), max(b for _, b in covering))


class QuoteSpan(_ItemTool[QuoteArgs, QuoteResult]):
    name: ClassVar[str] = ids.T_QUOTE_SPAN
    description: ClassVar[str] = (
        "Quote the exact words you rely on from a page of this item. Returns your evidence id, "
        "or V2_FAIL when the words are not on that page."
    )
    args_model = QuoteArgs
    result_model = QuoteResult

    async def run(self, args: QuoteArgs, ctx: RunContext) -> QuoteResult:
        refused = self._page_allowed(
            args.document_id, args.page_no, window=self.session.item.window
        )
        if refused is not None:
            self.refuse()
            return QuoteResult(error=refused)
        self.check_document(ctx, args.document_id)
        try:
            ev = ctx.docs.cite(
                args.document_id,
                Locator(
                    page=args.page_no,
                    bbox=None,
                    char_span=_span_of(ctx, args.document_id, args.page_no, args.quote),
                ),
                args.quote,
                side=EvidenceSide.REVIEWER.value,
            )
        except EvidenceError:
            ev = None
        if ev is None or not ev.quote or not ctx.verifier.verify(ev).verified:
            self.session.v2_failures += 1
            return QuoteResult(error=ids.V2_FAIL)
        ev = ev.model_copy(update={"verified": True})
        record_evidence(ev)
        self.session.minted[ev.evidence_id] = ev
        for span in self.session.item.spans:
            if (
                span.document_id == args.document_id
                and span.page == args.page_no
                and span.quote.strip() == args.quote.strip()
            ):
                self.session.minted_for.setdefault(span.evidence_id, ev.evidence_id)
        return QuoteResult(evidence_id=ev.evidence_id)


class SubmitVerdict(_ItemTool[SubmitArgs, SubmitResult]):
    name: ClassVar[str] = ids.T_SUBMIT_VERDICT
    description: ClassVar[str] = (
        "Submit your answers, once: every statement TRUE, FALSE or CANNOT_TELL, the evidence "
        "ids quote_span returned, and a short plain rationale. Code maps the answers; do not "
        "state a verdict."
    )
    args_model = SubmitArgs
    result_model = SubmitResult

    async def run(self, args: SubmitArgs, ctx: RunContext) -> SubmitResult:
        return submit(self.session, self.rubric, args, lane=ctx.mode)


def submit(session: ItemSession, rubric: Rubric, args: SubmitArgs, *, lane: str) -> SubmitResult:
    """Validate and map one submission (shared by the tool and the pipeline)."""
    item = session.item
    if session.submitted is not None:
        return SubmitResult(error="ALREADY_SUBMITTED")
    if args.target_finding_id not in item.target_ids:
        session.refusals += 1
        return SubmitResult(error=ids.OUT_OF_ITEM_SCOPE)
    if args.check_kind != item.check_kind:
        return SubmitResult(error=f"check_kind must be {item.check_kind}")
    unknown = [e for e in args.evidence_ids if e not in session.minted]
    if unknown:
        return SubmitResult(error=f"UNKNOWN_EVIDENCE: not minted by quote_span: {unknown}")
    if len(args.rationale.split()) > ids.RATIONALE_MAX_WORDS:
        return SubmitResult(error=f"rationale over {ids.RATIONALE_MAX_WORDS} words")
    try:
        verdict, rubric_item = rubric.map_answers(
            item.check_kind, args.answers, unit_incompatible=session.incompatible
        )
    except ValueError as exc:
        return SubmitResult(error=str(exc))
    session.submitted = Submitted(
        item_id=item.item_id,
        answers=dict(args.answers),
        verdict=verdict,
        rubric_item=rubric_item,
        evidence_ids=list(args.evidence_ids),
        rationale=args.rationale,
        lane="pipeline" if lane == "pipeline" else "agentic",
    )
    return SubmitResult(verdict=verdict, rubric_item=rubric_item)


def _cell(cell: Any) -> str:
    """Cell text; a price cell is withheld (every reviewer read is price_view false, §P.5)."""
    return "[price withheld]" if getattr(cell, "data_class", None) == "price" else str(cell.text)


def build_toolset(session: ItemSession, rubric: Rubric) -> ToolSet:
    return ToolSet.of(
        ReadPage(session, rubric),
        GetTable(session, rubric),
        GetFinding(session, rubric),
        ConvertUnits(session, rubric),
        QuoteSpan(session, rubric),
        SubmitVerdict(session, rubric),
    )
