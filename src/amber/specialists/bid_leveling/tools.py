"""Phased, read-only, scope-locked ToolSet for bid_leveling (DOC3 §P.3.6)."""

from __future__ import annotations

import math
from contextlib import suppress
from decimal import Decimal
from typing import Any, Literal

from pydantic import Field, ValidationError

from amber.core.contract import BidClockPhrase, OpenModel, StrictModel
from amber.core.contract.registries import DataClass
from amber.core.contract.tasks.bid_leveling import (
    TERM_FIELD_MODELS,
    BidDocKind,
    BidIdentifier,
    BidLineKind,
    CurrencyCode,
    DeliveryFirmness,
    MappingStatus,
    PlugBasis,
    Polarity,
    RequiredBy,
    TaxonomyCode,
    TermFields,
    YearMonth,
)
from amber.core.specialist import RunContext, ScopeLockError
from amber.core.tools import Tool, ToolSet, record_evidence, run_evidence, shared_toolset
from amber.specialists.bid_leveling import ids as bl_ids
from amber.specialists.bid_leveling.clarify.lint import check_cg2, check_cg3
from amber.specialists.bid_leveling.domain.atomize import atomize_clauses as domain_atomize
from amber.specialists.bid_leveling.domain.bands import estimate_band
from amber.specialists.bid_leveling.domain.clocks import clock_end_kind, to_clock_start
from amber.specialists.bid_leveling.domain.money import money_in_text, parse_amount
from amber.specialists.bid_leveling.domain.plugs import (
    BasisRefs,
    p2_band,
    p3_peer_band,
    validate_basis,
)
from amber.specialists.bid_leveling.domain.ranges import compute_leveled_range
from amber.specialists.bid_leveling.models import (
    AdjustmentRec,
    BaselineLineRec,
    BidLineRec,
    BidTermRec,
    ClauseRec,
    DeliveryClaimRec,
    LineMappingRec,
)
from amber.specialists.bid_leveling.session import (
    BaselineConflictRec,
    BidderIdentityRec,
    BidLevelingSession,
    ClarificationDraftRec,
    HandoffProposalRec,
    PlugProposalRec,
    StructureNoteRec,
)

__all__ = [
    "BASELINE_TOOL_NAMES",
    "BIDDER_TOOL_NAMES",
    "DRAFT_TOOL_NAMES",
    "PLUG_TOOL_NAMES",
    "build_toolset",
]

BASELINE_TOOL_NAMES = (
    "propose_baseline_line",
    "record_baseline_conflict",
    "record_supersession",
)
BIDDER_TOOL_NAMES = (
    "list_bid_documents",
    "record_bid_structure",
    "record_bidder_identity",
    "record_acknowledged_addenda",
    "record_bid_line",
    "atomize_clauses",
    "get_synonyms",
    "record_term",
    "record_delivery_claim",
    "map_line",
    "get_index_series",
)
PLUG_TOOL_NAMES = (
    "get_owner_estimate_line",
    "get_peer_line_stats",
    "propose_plug_basis",
    "compute_leveling",
    "request_handoff",
)
DRAFT_TOOL_NAMES = ("draft_question",)


def _check_bidder_scope(
    session: BidLevelingSession,
    ctx: RunContext,
    bidder_id: str,
    tool_name: str,
) -> None:
    bid = session.bids_by_id.get(bidder_id)
    if bid is None:
        raise ScopeLockError(f"unknown bidder_id {bidder_id!r}")
    session.isolation.record_access(
        bidder_id, scope_id=bid.scope_id, ref_id=bidder_id, tool_name=tool_name
    )
    if bid.scope_id not in ctx.scope_ids:
        raise ScopeLockError(
            f"cross-bidder scope read blocked: {bidder_id} scope {bid.scope_id!r} not in unit"
        )


def _check_doc_scope(
    session: BidLevelingSession,
    ctx: RunContext,
    bidder_id: str | None,
    document_id: str,
    tool_name: str,
) -> None:
    doc = ctx.docs.document(document_id)
    if bidder_id is not None:
        session.isolation.record_access(
            bidder_id, scope_id=doc.scope_id, ref_id=document_id, tool_name=tool_name
        )
    if doc.scope_id not in ctx.scope_ids:
        raise ScopeLockError(f"document {document_id!r} scope {doc.scope_id!r} outside unit scopes")


def _mark_price_evidence(session: BidLevelingSession, evidence_ids: list[str]) -> None:
    for eid in evidence_ids:
        session.price_evidence_ids.add(eid)
        ev = session.recorded_evidence.get(eid)
        if ev is None:
            try:
                ev = run_evidence(eid)
            except KeyError:
                ev = None
        if ev is not None:
            updated = ev.model_copy(update={"data_class": DataClass.PRICE})
            session.recorded_evidence[eid] = updated
            with suppress(RuntimeError):
                record_evidence(updated)


# --- 1. list_bid_documents -----------------------------------------------------------------------


class ListBidDocsArgs(StrictModel):
    bidder_id: str


class BidDocInfo(OpenModel):
    document_id: str
    doc_kind_guess: str
    pages: int


class ListBidDocsResult(OpenModel):
    bidder_id: str
    documents: list[BidDocInfo]


class ListBidDocumentsTool(Tool[ListBidDocsArgs, ListBidDocsResult]):
    name = "list_bid_documents"
    description = "List documents belonging strictly to one bidder_id in the current unit."
    args_model = ListBidDocsArgs
    result_model = ListBidDocsResult

    def __init__(self, session: BidLevelingSession) -> None:
        self._s = session

    async def run(self, args: ListBidDocsArgs, ctx: RunContext) -> ListBidDocsResult:
        _check_bidder_scope(self._s, ctx, args.bidder_id, self.name)
        bid = self._s.bids_by_id[args.bidder_id]
        docs: list[BidDocInfo] = []
        for did in bid.document_ids:
            _check_doc_scope(self._s, ctx, args.bidder_id, did, self.name)
            rec = ctx.docs.document(did)
            docs.append(
                BidDocInfo(
                    document_id=did,
                    doc_kind_guess=rec.doc_type,
                    pages=ctx.docs.page_count(did),
                )
            )
        return ListBidDocsResult(bidder_id=args.bidder_id, documents=docs)


# --- 2. record_bid_structure ---------------------------------------------------------------------


class RecordBidStructureArgs(StrictModel):
    bidder_id: str
    document_id: str
    doc_kind: BidDocKind
    governs: bool = False
    evidence_ids: list[str] = Field(min_length=1)


class RecordOkResult(OpenModel):
    ok: bool = True
    record_id: str
    rejected: bool = False
    reason: str | None = None


class RecordBidStructureTool(Tool[RecordBidStructureArgs, RecordOkResult]):
    name = "record_bid_structure"
    description = "Record document role classification and governing precedence for one bidder."
    args_model = RecordBidStructureArgs
    result_model = RecordOkResult

    def __init__(self, session: BidLevelingSession) -> None:
        self._s = session

    async def run(self, args: RecordBidStructureArgs, ctx: RunContext) -> RecordOkResult:
        _check_bidder_scope(self._s, ctx, args.bidder_id, self.name)
        _check_doc_scope(self._s, ctx, args.bidder_id, args.document_id, self.name)
        self._s.structure_notes.setdefault(args.bidder_id, []).append(
            StructureNoteRec(
                bidder_id=args.bidder_id,
                document_id=args.document_id,
                doc_kind=args.doc_kind,
                governs=args.governs,
                evidence_ids=tuple(args.evidence_ids),
            )
        )
        return RecordOkResult(record_id=f"{args.bidder_id}:{args.document_id}")


# --- 3. record_bidder_identity -------------------------------------------------------------------


class RecordIdentityArgs(StrictModel):
    bidder_id: str
    surface_name: str
    address_text: str | None = None
    postal_code: str | None = None
    country: str | None = None
    domain: str | None = None
    phone_business: str | None = None
    identifiers: list[BidIdentifier] = Field(default_factory=list[BidIdentifier])
    source_document_id: str = ""
    source_page: int = Field(default=1, ge=1)
    evidence_ids: list[str] = Field(min_length=1)


class RecordBidderIdentityTool(Tool[RecordIdentityArgs, RecordOkResult]):
    name = "record_bidder_identity"
    description = "Record price-free cover/header vendor identity fields for BL-HO-4/5."
    args_model = RecordIdentityArgs
    result_model = RecordOkResult

    def __init__(self, session: BidLevelingSession) -> None:
        self._s = session

    async def run(self, args: RecordIdentityArgs, ctx: RunContext) -> RecordOkResult:
        _check_bidder_scope(self._s, ctx, args.bidder_id, self.name)
        fields_to_check = [
            args.surface_name,
            args.address_text or "",
            args.postal_code or "",
            args.country or "",
            args.domain or "",
            args.phone_business or "",
            *[i.value for i in args.identifiers],
        ]
        if any(money_in_text(val) for val in fields_to_check if val):
            return RecordOkResult(
                ok=False,
                record_id=args.bidder_id,
                rejected=True,
                reason="BL-22: monetary text refused in price-free bidder identity",
            )
        doc_id = args.source_document_id or self._s.bids_by_id[args.bidder_id].document_ids[0]
        _check_doc_scope(self._s, ctx, args.bidder_id, doc_id, self.name)
        self._s.identities[args.bidder_id] = BidderIdentityRec(
            bidder_id=args.bidder_id,
            surface_name=args.surface_name.strip(),
            address_text=args.address_text,
            postal_code=args.postal_code,
            country=args.country,
            domain=args.domain,
            phone_business=args.phone_business,
            identifiers=tuple(args.identifiers),
            source_document_id=doc_id,
            source_page=args.source_page,
            evidence_ids=tuple(args.evidence_ids),
        )
        return RecordOkResult(record_id=args.bidder_id)


# --- 4-6. baseline tools -------------------------------------------------------------------------


class ProposeBaselineLineArgs(StrictModel):
    text: str
    spec_ref: str
    required_by: RequiredBy = "spec"
    taxonomy_family: TaxonomyCode | None = None
    quantity: Decimal | None = None
    unit: str | None = None
    item_ids: list[str] = Field(default_factory=list[str])
    evidence_ids: list[str] = Field(min_length=1)


class ProposeBaselineLineResult(OpenModel):
    line_id: str
    baseline_id: str


class ProposeBaselineLineTool(Tool[ProposeBaselineLineArgs, ProposeBaselineLineResult]):
    name = "propose_baseline_line"
    description = "Propose and dedupe an atomic scope baseline line from package documents."
    args_model = ProposeBaselineLineArgs
    result_model = ProposeBaselineLineResult

    def __init__(self, session: BidLevelingSession) -> None:
        self._s = session

    async def run(
        self, args: ProposeBaselineLineArgs, ctx: RunContext
    ) -> ProposeBaselineLineResult:
        del ctx
        bl_id = self._s.baseline_id or f"BL-{self._s.package_id}"
        self._s.baseline_id = bl_id
        lid = bl_ids.baseline_line_id(bl_id, args.spec_ref, args.text)
        if lid not in self._s.baseline_lines:
            self._s.baseline_lines[lid] = BaselineLineRec(
                line_id=lid,
                baseline_id=bl_id,
                text=args.text.strip(),
                spec_ref=args.spec_ref.strip(),
                taxonomy_family=args.taxonomy_family,
                quantity=args.quantity,
                unit=args.unit,
                required_by=args.required_by,
                item_ids=tuple(args.item_ids),
                evidence_ids=tuple(args.evidence_ids),
            )
        return ProposeBaselineLineResult(line_id=lid, baseline_id=bl_id)


class RecordBaselineConflictArgs(StrictModel):
    line_ids: list[str] = Field(min_length=1)
    variant: Literal["spec_vs_drawing", "spec_vs_rfq", "addendum_vs_base", "internal"]
    evidence_ids: list[str] = Field(min_length=2)


class RecordBaselineConflictTool(Tool[RecordBaselineConflictArgs, RecordOkResult]):
    name = "record_baseline_conflict"
    description = "Record a detected conflict across package scope baseline documents."
    args_model = RecordBaselineConflictArgs
    result_model = RecordOkResult

    def __init__(self, session: BidLevelingSession) -> None:
        self._s = session

    async def run(self, args: RecordBaselineConflictArgs, ctx: RunContext) -> RecordOkResult:
        del ctx
        bl_id = self._s.baseline_id or f"BL-{self._s.package_id}"
        self._s.baseline_conflicts.append(
            BaselineConflictRec(
                baseline_id=bl_id,
                baseline_line_ids=tuple(args.line_ids),
                variant=args.variant,
                evidence_ids=tuple(args.evidence_ids),
            )
        )
        return RecordOkResult(record_id=f"CF-{len(self._s.baseline_conflicts)}")


class RecordSupersessionArgs(StrictModel):
    line_id: str
    superseded_by_line_id: str
    addendum_document_id: str
    evidence_ids: list[str] = Field(min_length=1)


class RecordSupersessionTool(Tool[RecordSupersessionArgs, RecordOkResult]):
    name = "record_supersession"
    description = "Link a superseded baseline line to its superseding addendum line."
    args_model = RecordSupersessionArgs
    result_model = RecordOkResult

    def __init__(self, session: BidLevelingSession) -> None:
        self._s = session

    async def run(self, args: RecordSupersessionArgs, ctx: RunContext) -> RecordOkResult:
        _check_doc_scope(self._s, ctx, None, args.addendum_document_id, self.name)
        old = self._s.baseline_lines.get(args.line_id)
        if old is None:
            return RecordOkResult(
                ok=False, record_id=args.line_id, rejected=True, reason="unknown baseline line_id"
            )
        self._s.baseline_lines[args.line_id] = BaselineLineRec(
            line_id=old.line_id,
            baseline_id=old.baseline_id,
            text=old.text,
            spec_ref=old.spec_ref,
            taxonomy_family=old.taxonomy_family,
            quantity=old.quantity,
            unit=old.unit,
            required_by=old.required_by,
            superseded_by=args.superseded_by_line_id,
            item_ids=old.item_ids,
            evidence_ids=tuple(dict.fromkeys([*old.evidence_ids, *args.evidence_ids])),
        )
        return RecordOkResult(record_id=args.line_id)


# --- 7-13. bidder tools --------------------------------------------------------------------------


class RecordAddendaArgs(StrictModel):
    bidder_id: str
    addendum_nos: list[int]
    evidence_ids: list[str] = Field(min_length=1)


class RecordAcknowledgedAddendaTool(Tool[RecordAddendaArgs, RecordOkResult]):
    name = "record_acknowledged_addenda"
    description = "Record addendum numbers acknowledged by one bidder."
    args_model = RecordAddendaArgs
    result_model = RecordOkResult

    def __init__(self, session: BidLevelingSession) -> None:
        self._s = session

    async def run(self, args: RecordAddendaArgs, ctx: RunContext) -> RecordOkResult:
        _check_bidder_scope(self._s, ctx, args.bidder_id, self.name)
        seen = self._s.acknowledged_addenda.setdefault(args.bidder_id, [])
        for no in args.addendum_nos:
            if no not in seen:
                seen.append(no)
        return RecordOkResult(record_id=f"{args.bidder_id}:addenda")


class RecordBidLineArgs(StrictModel):
    bidder_id: str
    kind: BidLineKind
    amount: str | None = None
    currency: CurrencyCode | None = None
    quantity: Decimal | None = None
    unit: str | None = None
    baseline_line_id: str | None = None
    is_stated_total: bool = False
    version_tag: str = "v1"
    evidence_ids: list[str] = Field(min_length=1)


class BidLineResult(OpenModel):
    bid_line_id: str | None = None
    amount_parsed: Decimal | None = None
    currency: str | None = None
    accepted: bool = True
    reject_reason: str | None = None


class RecordBidLineTool(Tool[RecordBidLineArgs, BidLineResult]):
    name = "record_bid_line"
    description = (
        "Parse and record a price line, lump sum, adder, deduct, or alternate in code "
        "(rejects malformed or contradictory amounts)."
    )
    args_model = RecordBidLineArgs
    result_model = BidLineResult

    def __init__(self, session: BidLevelingSession) -> None:
        self._s = session

    async def run(self, args: RecordBidLineArgs, ctx: RunContext) -> BidLineResult:
        _check_bidder_scope(self._s, ctx, args.bidder_id, self.name)
        if not self._s.has_price_view:
            raise ScopeLockError("price_view required to record bid prices")
        bid = self._s.bids_by_id[args.bidder_id]
        ccy_hint = args.currency or bid.currency
        _mark_price_evidence(self._s, args.evidence_ids)
        if args.amount is None:
            return BidLineResult(accepted=False, reject_reason="amount_text_missing")
        parsed = parse_amount(args.amount, currency_hint=ccy_hint)
        if parsed is None:
            return BidLineResult(
                accepted=False,
                reject_reason="V3/parse_amount failed: babel and price_parser did not agree",
            )
        if args.is_stated_total:
            self._s.stated_totals.setdefault(args.bidder_id, []).append(
                (args.version_tag, parsed.amount, parsed.currency)
            )
            return BidLineResult(
                bid_line_id=f"TOT-{args.bidder_id}-{len(self._s.stated_totals[args.bidder_id])}",
                amount_parsed=parsed.amount,
                currency=parsed.currency,
                accepted=True,
            )
        lines = self._s.bid_lines.setdefault(args.bidder_id, [])
        lid = (
            "BLN-"
            + bl_ids.computation_id(
                "bid_line",
                "1",
                {
                    "bidder_id": args.bidder_id,
                    "kind": args.kind,
                    "amount": str(parsed.amount),
                    "ordinal": len(lines),
                    "evidence_ids": args.evidence_ids,
                },
            )[4:14]
        )
        rec = BidLineRec(
            bid_line_id=lid,
            bidder_id=args.bidder_id,
            kind=args.kind,
            amount=parsed.amount,
            currency=parsed.currency,
            quantity=args.quantity,
            unit=args.unit,
            baseline_line_id=args.baseline_line_id,
            evidence_ids=tuple(args.evidence_ids),
        )
        lines.append(rec)
        return BidLineResult(
            bid_line_id=lid,
            amount_parsed=parsed.amount,
            currency=parsed.currency,
            accepted=True,
        )


class AtomizeClausesArgs(StrictModel):
    bidder_id: str
    document_id: str
    page_range: tuple[int, int] = (1, 1)


class ClauseView(OpenModel):
    clause_id: str
    document_id: str
    locator: dict[str, Any]
    text_hash: str
    atomizer_version: str
    text: str


class AtomizeClausesResult(OpenModel):
    clauses: list[ClauseView]


class AtomizeClausesTool(Tool[AtomizeClausesArgs, AtomizeClausesResult]):
    name = "atomize_clauses"
    description = "Split document pages into deterministic single-obligation clauses for coding."
    args_model = AtomizeClausesArgs
    result_model = AtomizeClausesResult

    def __init__(self, session: BidLevelingSession) -> None:
        self._s = session

    def spec(self) -> dict[str, Any]:
        """A pair printed as `prefixItems` has no `items`, which some providers refuse."""
        spec = super().spec()
        spec["parameters"]["properties"]["page_range"] = {
            "default": [1, 1],
            "items": {"type": "integer"},
            "maxItems": 2,
            "minItems": 2,
            "title": "Page Range",
            "type": "array",
        }
        return spec

    async def run(self, args: AtomizeClausesArgs, ctx: RunContext) -> AtomizeClausesResult:
        _check_bidder_scope(self._s, ctx, args.bidder_id, self.name)
        _check_doc_scope(self._s, ctx, args.bidder_id, args.document_id, self.name)
        rec = ctx.docs.document(args.document_id)
        max_p = ctx.docs.page_count(args.document_id)
        p_lo = max(1, args.page_range[0])
        p_hi = min(max_p, max(p_lo, args.page_range[1]))
        collected: list[ClauseRec] = []
        existing_ids = {c.clause_id for c in self._s.clauses.get(args.bidder_id, ())}
        for pno in range(p_lo, p_hi + 1):
            page_text = ctx.docs.page(args.document_id, pno).text
            chunked = domain_atomize(
                page_text,
                document_id=args.document_id,
                document_lineage_id=rec.document_version_hash,
                page=pno,
                version=bl_ids.ATOMIZER_VERSION,
            )
            for cl in chunked:
                collected.append(cl)
                if cl.clause_id not in existing_ids:
                    existing_ids.add(cl.clause_id)
                    self._s.clauses.setdefault(args.bidder_id, []).append(cl)
        return AtomizeClausesResult(
            clauses=[
                ClauseView(
                    clause_id=c.clause_id,
                    document_id=c.document_id,
                    locator=dict(c.locator),
                    text_hash=c.text_hash,
                    atomizer_version=c.atomizer_version,
                    text=c.text,
                )
                for c in collected
            ]
        )


class GetSynonymsArgs(StrictModel):
    bidder_id: str
    taxonomy_code: TaxonomyCode


class SynonymsResult(OpenModel):
    taxonomy_code: str
    version: str
    phrases: list[str]
    sweep_log_ref: str


class GetSynonymsTool(Tool[GetSynonymsArgs, SynonymsResult]):
    name = "get_synonyms"
    description = "Fetch versioned taxonomy synonym list and register BL-11 sweep coverage."
    args_model = GetSynonymsArgs
    result_model = SynonymsResult

    def __init__(self, session: BidLevelingSession) -> None:
        self._s = session

    async def run(self, args: GetSynonymsArgs, ctx: RunContext) -> SynonymsResult:
        _check_bidder_scope(self._s, ctx, args.bidder_id, self.name)
        entry = self._s.cfg.synonyms.get(args.taxonomy_code)
        phrases = list(entry.phrases) if entry is not None else []
        bid = self._s.bids_by_id[args.bidder_id]
        swept = self._s.synonym_sweeps.setdefault(args.bidder_id, {})
        docs_set = swept.setdefault(args.taxonomy_code, set())
        docs_set.update(bid.document_ids)
        log_ref = f"SWP-{args.bidder_id}-{args.taxonomy_code}-{self._s.cfg.synonyms_version}"
        return SynonymsResult(
            taxonomy_code=args.taxonomy_code,
            version=self._s.cfg.synonyms_version,
            phrases=phrases,
            sweep_log_ref=log_ref,
        )


class RecordTermArgs(StrictModel):
    bidder_id: str
    taxonomy_code: TaxonomyCode | None
    polarity: Polarity
    fields: dict[str, Any] = Field(default_factory=dict)
    clause_ids: list[str] = Field(min_length=1)
    agreement: Decimal = Decimal("1.0")
    category_tag: str | None = None
    evidence_ids: list[str] = Field(min_length=1)


class RecordTermResult(OpenModel):
    term_id: str
    taxonomy_status: Literal["classified", "unclassified"]
    rejected: bool = False
    reason: str | None = None


class RecordTermTool(Tool[RecordTermArgs, RecordTermResult]):
    name = "record_term"
    description = "Record one extracted exclusion, condition, or qualification term."
    args_model = RecordTermArgs
    result_model = RecordTermResult

    def __init__(self, session: BidLevelingSession) -> None:
        self._s = session

    async def run(self, args: RecordTermArgs, ctx: RunContext) -> RecordTermResult:
        _check_bidder_scope(self._s, ctx, args.bidder_id, self.name)
        status: Literal["classified", "unclassified"] = (
            "unclassified"
            if args.taxonomy_code is None or args.agreement < self._s.cfg.bl20_agreement
            else "classified"
        )
        code = None if status == "unclassified" else args.taxonomy_code
        field_model = TERM_FIELD_MODELS.get(code) if code is not None else None
        validated_fields = TermFields()
        if field_model is not None:
            # The code names the term and its clause; the details are optional. Details that cannot
            # be read are left out, never a reason to lose the whole review.
            with suppress(ValidationError):
                validated_fields = field_model.model_validate(args.fields)
        tid = (
            "TRM-"
            + bl_ids.computation_id(
                "term",
                "1",
                {
                    "bidder_id": args.bidder_id,
                    "code": code,
                    "clause_ids": args.clause_ids,
                    "polarity": args.polarity,
                },
            )[4:14]
        )
        rec = BidTermRec(
            term_id=tid,
            bidder_id=args.bidder_id,
            taxonomy_code=code,
            taxonomy_status=status,
            clause_ids=tuple(args.clause_ids),
            polarity=args.polarity,
            fields=validated_fields,
            agreement=args.agreement,
            evidence_ids=tuple(args.evidence_ids),
            category_tag=args.category_tag,
        )
        self._s.terms.setdefault(args.bidder_id, []).append(rec)
        return RecordTermResult(term_id=tid, taxonomy_status=status)


class RecordDeliveryClaimArgs(StrictModel):
    bidder_id: str
    weeks_low: Decimal
    weeks_high: Decimal
    clock_phrase: BidClockPhrase
    end_class: Literal["ex_works_ship", "delivered", "other"] = "delivered"
    firmness: DeliveryFirmness = "estimate"
    valid_until: str | None = None
    quote_date: str | None = None
    delivery_evidence_id: str
    clock_phrase_evidence_id: str
    evidence_ids: list[str] = Field(min_length=1)


class RecordDeliveryClaimTool(Tool[RecordDeliveryClaimArgs, RecordOkResult]):
    name = "record_delivery_claim"
    description = "Record a bidder delivery claim using BidClockPhrase (code maps ClockStart)."
    args_model = RecordDeliveryClaimArgs
    result_model = RecordOkResult

    def __init__(self, session: BidLevelingSession) -> None:
        self._s = session

    async def run(self, args: RecordDeliveryClaimArgs, ctx: RunContext) -> RecordOkResult:
        from datetime import date as _dt

        _check_bidder_scope(self._s, ctx, args.bidder_id, self.name)
        if args.weeks_high < args.weeks_low:
            return RecordOkResult(
                ok=False,
                record_id=args.bidder_id,
                rejected=True,
                reason="weeks_high must be >= weeks_low",
            )
        bid = self._s.bids_by_id[args.bidder_id]
        item = self._s.item
        cid = f"DCL-{args.bidder_id}-{item.item_id if item else 'ITEM'}"
        rec = DeliveryClaimRec(
            claim_id=cid,
            bidder_id=args.bidder_id,
            item_id=item.item_id if item else "ITEM",
            quantity=item.quantity if item else 1,
            weeks_low=args.weeks_low,
            weeks_high=args.weeks_high,
            clock_phrase=args.clock_phrase,
            clock_start=to_clock_start(args.clock_phrase),
            clock_end=clock_end_kind(args.end_class),
            firmness=args.firmness,
            quote_date=_dt.fromisoformat(args.quote_date) if args.quote_date else bid.bid_date,
            valid_until=_dt.fromisoformat(args.valid_until) if args.valid_until else None,
            delivery_evidence_id=args.delivery_evidence_id,
            clock_phrase_evidence_id=args.clock_phrase_evidence_id,
            evidence_ids=tuple(args.evidence_ids),
            company_id=bid.company_id,
        )
        self._s.delivery_claims[args.bidder_id] = rec
        return RecordOkResult(record_id=cid)


class MapLineArgs(StrictModel):
    baseline_line_id: str
    bidder_id: str
    status: MappingStatus
    bid_line_ids: list[str] = Field(default_factory=list[str])
    term_ids: list[str] = Field(default_factory=list[str])
    sweep_log_ref: str | None = None
    agreement: Decimal = Decimal("1.0")
    included_qty: Decimal | None = None
    required_qty: Decimal | None = None
    qty_unit: str | None = None
    evidence_ids: list[str] = Field(default_factory=list[str])


class MapLineResult(OpenModel):
    mapping_id: str
    rejected: bool = False
    reason: str | None = None


class MapLineTool(Tool[MapLineArgs, MapLineResult]):
    name = "map_line"
    description = "Map one baseline line for a bidder (BL-11 requires synonym sweep for silent)."
    args_model = MapLineArgs
    result_model = MapLineResult

    def __init__(self, session: BidLevelingSession) -> None:
        self._s = session

    async def run(self, args: MapLineArgs, ctx: RunContext) -> MapLineResult:
        _check_bidder_scope(self._s, ctx, args.bidder_id, self.name)
        mid = f"{args.bidder_id}:{args.baseline_line_id}"
        if args.status == "silent":
            swept = self._s.synonym_sweeps.get(args.bidder_id, {})
            if not args.sweep_log_ref or not swept:
                return MapLineResult(
                    mapping_id=mid,
                    rejected=True,
                    reason="BL-11: map_line(status='silent') requires a logged synonym sweep",
                )
        rec = LineMappingRec(
            baseline_line_id=args.baseline_line_id,
            bidder_id=args.bidder_id,
            status=args.status,
            bid_line_ids=tuple(args.bid_line_ids),
            term_ids=tuple(args.term_ids),
            sweep_log_ref=args.sweep_log_ref,
            included_qty=args.included_qty,
            required_qty=args.required_qty,
            qty_unit=args.qty_unit,
            agreement=args.agreement,
        )
        self._s.mappings.setdefault(args.bidder_id, {})[args.baseline_line_id] = rec
        return MapLineResult(mapping_id=mid)


class GetIndexSeriesArgs(StrictModel):
    bidder_id: str
    series_id: str
    from_month: YearMonth
    to_month: YearMonth


class IndexPointView(OpenModel):
    month: str
    value: Decimal
    preliminary: bool


class GetIndexSeriesResult(OpenModel):
    series_id: str
    snapshot_id: str | None = None
    points: list[IndexPointView]
    unavailable_reason: str | None = None


class GetIndexSeriesTool(Tool[GetIndexSeriesArgs, GetIndexSeriesResult]):
    name = "get_index_series"
    description = "Read PPI index series values strictly from the run's registered snapshot."
    args_model = GetIndexSeriesArgs
    result_model = GetIndexSeriesResult

    def __init__(self, session: BidLevelingSession) -> None:
        self._s = session

    async def run(self, args: GetIndexSeriesArgs, ctx: RunContext) -> GetIndexSeriesResult:
        _check_bidder_scope(self._s, ctx, args.bidder_id, self.name)
        snap = self._s.snapshot
        if snap is None:
            return GetIndexSeriesResult(
                series_id=args.series_id,
                points=[],
                unavailable_reason="no_snapshot_loaded",
            )
        sid = args.series_id.strip().upper()
        ser = snap.series.get(sid)
        if ser is None:
            return GetIndexSeriesResult(
                series_id=sid,
                snapshot_id=snap.snapshot_id,
                points=[],
                unavailable_reason="series_not_in_snapshot",
            )
        pts = [
            IndexPointView(month=p.month, value=p.value, preliminary=p.preliminary)
            for p in ser.points
            if args.from_month <= p.month <= args.to_month
        ]
        return GetIndexSeriesResult(series_id=sid, snapshot_id=snap.snapshot_id, points=pts)


# --- 14-19. plug tools ---------------------------------------------------------------------------


class GetOwnerEstimateLineArgs(StrictModel):
    baseline_line_id: str


class OwnerEstimateLineResult(OpenModel):
    baseline_line_id: str
    found: bool
    point: Decimal | None = None
    low: Decimal | None = None
    high: Decimal | None = None
    evidence_id: str | None = None


class GetOwnerEstimateLineTool(Tool[GetOwnerEstimateLineArgs, OwnerEstimateLineResult]):
    name = "get_owner_estimate_line"
    description = "Read owner estimate point and class band for one baseline line (price_view)."
    args_model = GetOwnerEstimateLineArgs
    result_model = OwnerEstimateLineResult

    def __init__(self, session: BidLevelingSession) -> None:
        self._s = session

    async def run(self, args: GetOwnerEstimateLineArgs, ctx: RunContext) -> OwnerEstimateLineResult:
        del ctx
        if not self._s.has_price_view:
            raise ScopeLockError("price_view required for get_owner_estimate_line")
        pt = self._s.owner_estimate_by_line.get(args.baseline_line_id)
        if pt is None:
            return OwnerEstimateLineResult(baseline_line_id=args.baseline_line_id, found=False)
        bands = estimate_band(self._s.owner_estimate_class, self._s.cfg.plug_bands)
        lo, hi = p2_band(
            pt,
            self._s.owner_estimate_class,
            None,
            {self._s.owner_estimate_class: bands, "unknown": bands},
        )
        return OwnerEstimateLineResult(
            baseline_line_id=args.baseline_line_id,
            found=True,
            point=pt,
            low=lo,
            high=hi,
            evidence_id=self._s.owner_estimate_evidence_by_line.get(args.baseline_line_id),
        )


class GetPeerLineStatsArgs(StrictModel):
    baseline_line_id: str
    exclude_bidder_id: str


class PeerLineStatsResult(OpenModel):
    baseline_line_id: str
    suppressed: bool
    reason: str | None = None
    n: int
    median: Decimal | None = None
    geomean: Decimal | None = None
    min_amount: Decimal | None = None
    max_amount: Decimal | None = None
    currency: str | None = None


class GetPeerLineStatsTool(Tool[GetPeerLineStatsArgs, PeerLineStatsResult]):
    name = "get_peer_line_stats"
    description = (
        "Aggregate peer pricing stats (median/geomean/min/max) for plug phase; "
        "suppressed when n < ps_min_n (BL-25). Returns no bidder names or text."
    )
    args_model = GetPeerLineStatsArgs
    result_model = PeerLineStatsResult

    def __init__(self, session: BidLevelingSession) -> None:
        self._s = session

    async def run(self, args: GetPeerLineStatsArgs, ctx: RunContext) -> PeerLineStatsResult:
        del ctx
        if not self._s.has_price_view:
            raise ScopeLockError("price_view required for get_peer_line_stats")
        amounts = sorted(self._s.peer_amounts_for(args.baseline_line_id, args.exclude_bidder_id))
        n = len(amounts)
        if n < self._s.cfg.ps_min_n:
            return PeerLineStatsResult(
                baseline_line_id=args.baseline_line_id,
                suppressed=True,
                reason="n<ps_min_n",
                n=n,
            )
        mid = n // 2
        median = amounts[mid] if n % 2 == 1 else (amounts[mid - 1] + amounts[mid]) / Decimal("2")
        geomean = Decimal(str(round(math.exp(sum(math.log(float(a)) for a in amounts) / n), 4)))
        return PeerLineStatsResult(
            baseline_line_id=args.baseline_line_id,
            suppressed=False,
            n=n,
            median=median,
            geomean=geomean,
            min_amount=amounts[0],
            max_amount=amounts[-1],
            currency=self._s.currency_basis,
        )


class ProposePlugBasisArgs(StrictModel):
    bidder_id: str
    baseline_line_id: str
    basis: Literal["P2_owner_estimate", "P3_peer_priced"]
    ref: str
    evidence_ids: list[str] = Field(default_factory=list[str])


class ProposePlugBasisResult(OpenModel):
    basis_id: str
    valid: bool
    reject_reason: str | None = None
    low: Decimal | None = None
    high: Decimal | None = None


class ProposePlugBasisTool(Tool[ProposePlugBasisArgs, ProposePlugBasisResult]):
    name = "propose_plug_basis"
    description = "Validate a proposed P2 owner-estimate or P3 peer-priced plug basis in code."
    args_model = ProposePlugBasisArgs
    result_model = ProposePlugBasisResult

    def __init__(self, session: BidLevelingSession) -> None:
        self._s = session

    async def run(self, args: ProposePlugBasisArgs, ctx: RunContext) -> ProposePlugBasisResult:
        del ctx
        if not self._s.has_price_view:
            raise ScopeLockError("price_view required for propose_plug_basis")
        if args.bidder_id not in self._s.bids_by_id:
            return ProposePlugBasisResult(
                basis_id=f"PLG-{args.bidder_id}-{args.baseline_line_id}",
                valid=False,
                reject_reason="unknown bidder_id",
            )
        peers = self._s.peer_amounts_for(args.baseline_line_id, args.bidder_id)
        est_pt = self._s.owner_estimate_by_line.get(args.baseline_line_id)
        basis_lit: PlugBasis = args.basis
        check = validate_basis(
            basis_lit,
            BasisRefs(
                evidence_ids=tuple(args.evidence_ids),
                estimate_present=(est_pt is not None),
                peer_count=len(peers),
            ),
        )
        pid = f"PLG-{args.bidder_id}-{args.baseline_line_id}"
        if not check.ok:
            rec = PlugProposalRec(
                proposal_id=pid,
                bidder_id=args.bidder_id,
                baseline_line_id=args.baseline_line_id,
                basis=basis_lit,
                ref=args.ref,
                evidence_ids=tuple(args.evidence_ids),
                valid=False,
                reject_reason=check.reason,
            )
            self._s.plug_proposals.setdefault(args.bidder_id, {})[args.baseline_line_id] = rec
            return ProposePlugBasisResult(basis_id=pid, valid=False, reject_reason=check.reason)

        lo: Decimal | None = None
        hi: Decimal | None = None
        if basis_lit == "P2_owner_estimate" and est_pt is not None:
            bands = estimate_band(self._s.owner_estimate_class, self._s.cfg.plug_bands)
            lo, hi = p2_band(
                est_pt,
                self._s.owner_estimate_class,
                None,
                {self._s.owner_estimate_class: bands, "unknown": bands},
            )
        elif basis_lit == "P3_peer_priced":
            band = p3_peer_band(peers)
            if band is not None:
                lo, hi = band

        rec = PlugProposalRec(
            proposal_id=pid,
            bidder_id=args.bidder_id,
            baseline_line_id=args.baseline_line_id,
            basis=basis_lit,
            ref=args.ref,
            evidence_ids=tuple(args.evidence_ids),
            low=lo,
            high=hi,
            valid=True,
        )
        self._s.plug_proposals.setdefault(args.bidder_id, {})[args.baseline_line_id] = rec
        return ProposePlugBasisResult(basis_id=pid, valid=True, low=lo, high=hi)


class ComputeLevelingArgs(StrictModel):
    bidder_id: str


class ComputeLevelingResult(OpenModel):
    bidder_id: str
    base: Decimal
    stated_sum: Decimal
    est_low: Decimal
    est_high: Decimal
    low: Decimal
    high: Decimal
    open: bool


class ComputeLevelingTool(Tool[ComputeLevelingArgs, ComputeLevelingResult]):
    name = "compute_leveling"
    description = "Inspect the deterministic leveled range for one bidder (read-only)."
    args_model = ComputeLevelingArgs
    result_model = ComputeLevelingResult

    def __init__(self, session: BidLevelingSession) -> None:
        self._s = session

    async def run(self, args: ComputeLevelingArgs, ctx: RunContext) -> ComputeLevelingResult:
        del ctx
        if not self._s.has_price_view:
            raise ScopeLockError("price_view required for compute_leveling")
        bid = self._s.bids_by_id[args.bidder_id]
        lines = self._s.bid_lines.get(args.bidder_id, ())
        base_lines = [
            ln.amount
            for ln in lines
            if ln.kind in ("price_line", "lump_sum", "allowance", "unit_rate")
        ]
        base = sum(base_lines, Decimal("0"))
        adjs: list[AdjustmentRec] = list(self._s.adjustments.get(args.bidder_id, ()))
        if not adjs:
            for ln in lines:
                if ln.kind in ("adder", "deduct"):
                    signed = ln.amount if ln.kind == "adder" else -abs(ln.amount)
                    adjs.append(
                        AdjustmentRec(
                            adj_id=f"ADJ-{ln.bid_line_id}",
                            bidder_id=args.bidder_id,
                            baseline_line_id=ln.baseline_line_id or "BASE",
                            bucket="stated",
                            low=signed,
                            high=signed,
                            plug_basis="P1_stated",
                            basis_evidence_ids=ln.evidence_ids,
                        )
                    )
        cid = bl_ids.computation_id(
            "compute_leveling", "1", {"bidder_id": args.bidder_id, "base": str(base)}
        )
        rng = compute_leveled_range(
            args.bidder_id, base, adjs, computation_id=cid, currency=bid.currency
        )
        return ComputeLevelingResult(
            bidder_id=rng.bidder_id,
            base=rng.base,
            stated_sum=rng.stated_sum,
            est_low=rng.est_low,
            est_high=rng.est_high,
            low=rng.low,
            high=rng.high,
            open=rng.open,
        )


class RequestHandoffArgs(StrictModel):
    reason_code: Literal["BL-HO-1", "BL-HO-2", "BL-HO-3", "BL-HO-4", "BL-HO-5"]
    bidder_id: str | None = None
    finding_ids: list[str] = Field(default_factory=list[str])


class RequestHandoffResult(OpenModel):
    proposal_id: str


class RequestHandoffTool(Tool[RequestHandoffArgs, RequestHandoffResult]):
    name = "request_handoff"
    description = "Record a handoff proposal (handoff payload builder runs in B7 post_core)."
    args_model = RequestHandoffArgs
    result_model = RequestHandoffResult

    def __init__(self, session: BidLevelingSession) -> None:
        self._s = session

    async def run(self, args: RequestHandoffArgs, ctx: RunContext) -> RequestHandoffResult:
        del ctx
        pid = f"HOP-{args.reason_code}-{len(self._s.handoff_proposals) + 1}"
        self._s.handoff_proposals.append(
            HandoffProposalRec(
                proposal_id=pid,
                reason_code=args.reason_code,
                bidder_id=args.bidder_id,
                finding_ids=tuple(args.finding_ids),
            )
        )
        return RequestHandoffResult(proposal_id=pid)


# --- 20. draft_question --------------------------------------------------------------------------


class DraftQuestionArgs(StrictModel):
    bidder_id: str
    issue_finding_id: str
    template_id: str = "tpl_line_silent"
    template_set_version: str = "bl-clarify-1.0"
    text: str


class DraftQuestionResult(OpenModel):
    draft_id: str
    cg2_pass: bool
    cg3_flag: bool
    reasons: list[str]


class DraftQuestionTool(Tool[DraftQuestionArgs, DraftQuestionResult]):
    name = "draft_question"
    description = "Lint a draft clarification question against CG-2 and CG-3 (BL-17)."
    args_model = DraftQuestionArgs
    result_model = DraftQuestionResult

    def __init__(self, session: BidLevelingSession) -> None:
        self._s = session

    async def run(self, args: DraftQuestionArgs, ctx: RunContext) -> DraftQuestionResult:
        _check_bidder_scope(self._s, ctx, args.bidder_id, self.name)
        other_names: list[str] = []
        other_ids: list[str] = []
        other_amts: list[str] = []
        for oid, obid in self._s.bids_by_id.items():
            if oid == args.bidder_id:
                continue
            other_names.append(oid)
            ident = self._s.identities.get(oid)
            if ident is not None:
                other_names.append(ident.surface_name)
                other_ids.extend(i.value for i in ident.identifiers)
            if obid.company_id:
                other_ids.append(obid.company_id)
            for ln in self._s.bid_lines.get(oid, ()):
                other_amts.append(str(ln.amount))
            bundle = self._s.bundles.get(oid)
            if bundle is not None and bundle.leveled_range is not None:
                other_amts.append(str(bundle.leveled_range.low))
                other_amts.append(str(bundle.leveled_range.high))

        cg2 = check_cg2(
            args.text,
            bidder_id=args.bidder_id,
            other_bidder_names=other_names,
            other_bidder_identifiers=other_ids,
            other_bidder_amounts=other_amts,
            cfg=self._s.cfg,
        )
        cg3 = check_cg3(args.text)
        did = f"DRF-{args.bidder_id}-{len(self._s.drafts) + 1}"
        existing_bad = [
            d
            for d in self._s.drafts
            if d.bidder_id == args.bidder_id and d.issue_finding_id == args.issue_finding_id
        ]
        rewrites_used = len(existing_bad)
        status = (
            "draft" if cg2.passed else ("dropped_after_rewrite" if rewrites_used >= 1 else "retry")
        )
        if cg2.passed or rewrites_used >= 1:
            self._s.drafts = [
                d
                for d in self._s.drafts
                if not (
                    d.bidder_id == args.bidder_id and d.issue_finding_id == args.issue_finding_id
                )
            ]
            self._s.drafts.append(
                ClarificationDraftRec(
                    draft_id=did,
                    bidder_id=args.bidder_id,
                    issue_finding_id=args.issue_finding_id,
                    template_id=args.template_id,
                    template_set_version=args.template_set_version,
                    question_text=args.text.strip(),
                    cg2_pass=cg2.passed,
                    cg3_flag=cg3,
                    rewrites_used=rewrites_used,
                    status="draft" if cg2.passed else "dropped_after_rewrite",
                )
            )
        else:
            # Record first failed attempt so a 2nd failure knows a rewrite was attempted.
            self._s.drafts.append(
                ClarificationDraftRec(
                    draft_id=did,
                    bidder_id=args.bidder_id,
                    issue_finding_id=args.issue_finding_id,
                    template_id=args.template_id,
                    template_set_version=args.template_set_version,
                    question_text=args.text.strip(),
                    cg2_pass=False,
                    cg3_flag=cg3,
                    rewrites_used=0,
                    status=status,
                )
            )
        return DraftQuestionResult(
            draft_id=did,
            cg2_pass=cg2.passed,
            cg3_flag=cg3,
            reasons=list(cg2.reasons),
        )


def build_toolset(
    session: BidLevelingSession,
    *,
    phase: str,
    include_shared: bool = True,
) -> ToolSet:
    """Build phase-gated ToolSet ensuring zero peer tools inside `bidder` phase (DOC3 §P.3.4)."""
    tools: list[Tool[Any, Any]] = []
    if include_shared:
        shared = shared_toolset()
        tools.extend(shared[name] for name in shared)

    if phase == "baseline":
        tools.extend(
            (
                ProposeBaselineLineTool(session),
                RecordBaselineConflictTool(session),
                RecordSupersessionTool(session),
            )
        )
    elif phase == "bidder":
        tools.extend(
            (
                ListBidDocumentsTool(session),
                RecordBidStructureTool(session),
                RecordBidderIdentityTool(session),
                RecordAcknowledgedAddendaTool(session),
                RecordBidLineTool(session),
                AtomizeClausesTool(session),
                GetSynonymsTool(session),
                RecordTermTool(session),
                RecordDeliveryClaimTool(session),
                MapLineTool(session),
                GetIndexSeriesTool(session),
            )
        )
    elif phase == "plug":
        tools.extend(
            (
                GetOwnerEstimateLineTool(session),
                GetPeerLineStatsTool(session),
                ProposePlugBasisTool(session),
                ComputeLevelingTool(session),
                RequestHandoffTool(session),
            )
        )
    elif phase == "draft":
        tools.append(DraftQuestionTool(session))
    else:
        raise ValueError(f"unknown bid_leveling toolset phase: {phase!r}")

    return ToolSet.of(*tools)
