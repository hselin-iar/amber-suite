"""Read and cite scoped product evidence."""

import re
from collections.abc import AsyncIterator, Iterator, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from amber.core.contract import (
    DataClass,
    Evidence,
    EvidenceSide,
    EvidenceTier,
    FetchReceipt,
    Locator,
)
from amber.core.evidence import CiteError
from amber.core.fetch import FetchedPage, FetchTarget
from amber.core.specialist import RunContext
from amber.core.store import ScopeViolation
from amber.core.tools import Tool

from .domain.clause import ClauseInput, ClauseSpan, scan_clause_candidates
from .domain.domains import registrable_domain
from .domain.normalize import find_model_span
from .verify.gates import GateReport, run_gates
from .verify.sources import Proposal, SourceView

_BLOCKING = {"NOT_PERMITTED", "SOLE_SOURCE"}


@dataclass(frozen=True)
class LocatedText:
    document_id: str
    locator: Locator
    text: str


def _lines(ctx: RunContext, document_id: str) -> Iterator[LocatedText]:
    if document_id not in ctx.request.document_ids:
        raise ScopeViolation("Product evidence must be listed on the request")
    Tool.check_document(ctx, document_id)
    for number in range(1, ctx.docs.page_count(document_id) + 1):
        text = ctx.docs.page(document_id, number).text
        offset = 0
        for line in text.splitlines(keepends=True):
            content = line.rstrip("\r\n")
            if content.strip():
                yield LocatedText(
                    document_id,
                    Locator(page=number, bbox=None, char_span=(offset, offset + len(content))),
                    content,
                )
            offset += len(line)


def verified_text(
    ctx: RunContext,
    document_id: str,
    locator: Locator,
    quote: str,
    *,
    side: Literal[EvidenceSide.CLAIM, EvidenceSide.REQUIREMENT, EvidenceSide.WEB],
    tier: EvidenceTier | None = None,
) -> Evidence | None:
    try:
        evidence = ctx.docs.cite(document_id, locator, quote, side=side, tier=tier)
    except CiteError:
        return None
    if evidence.data_class == DataClass.PRICE or not ctx.verifier.verify(evidence).verified:
        return None
    return evidence.model_copy(update={"verified": True})


def blocking_clause(
    ctx: RunContext, document_ids: Sequence[str]
) -> tuple[ClauseSpan, Evidence] | None:
    for document_id in dict.fromkeys(document_ids):
        spans = scan_clause_candidates(
            [
                ClauseInput(row.document_id, row.locator, row.text)
                for row in _lines(ctx, document_id)
            ]
        )
        for span in spans:
            if span.keyword_outcome not in _BLOCKING:
                continue
            evidence = verified_text(
                ctx, span.document_id, span.locator, span.text, side=EvidenceSide.REQUIREMENT
            )
            if evidence is not None:
                return span, evidence
    return None


def resolve_datasheet(
    ctx: RunContext, document_ids: Sequence[str], maker: str, model: str
) -> Evidence | None:
    for document_id in dict.fromkeys(document_ids):
        for row in _lines(ctx, document_id):
            maker_span = find_model_span(row.text, maker)
            model_span = find_model_span(row.text, model)
            if maker_span is None or model_span is None or maker_span.end > model_span.start:
                continue
            evidence = verified_text(
                ctx, row.document_id, row.locator, row.text, side=EvidenceSide.CLAIM
            )
            if evidence is not None:
                return evidence
    return None


@dataclass(frozen=True)
class ObservedProduct:
    evidence: Evidence
    maker_domain: str
    receipt_id: str


@dataclass(frozen=True)
class SnapshotPage:
    document_id: str
    text: str
    receipt: FetchReceipt
    domain: str
    official_domains: frozenset[str]


async def _snapshot_pages(
    ctx: RunContext, equipment_class: str, limit: int
) -> AsyncIterator[SnapshotPage]:
    fetch = ctx.fetch
    if fetch is None or ctx.request.mode != "OFFLINE_SNAPSHOT" or not ctx.request.snapshot_id:
        return
    official = fetch.maker_domains(equipment_class)
    if not official:
        return

    # Only the public class vocabulary enters the query.
    search = await fetch.search_snapshot(
        f"{equipment_class.replace('_', ' ')} datasheet", source_ids=None, max_results=limit
    )
    for hit in search.hits[:limit]:
        if hit.snapshot_page_id is None or registrable_domain(hit.url) not in official:
            continue
        result = await fetch.fetch(
            FetchTarget(snapshot_page_id=hit.snapshot_page_id), purpose="verify_candidate"
        )
        if not isinstance(result, FetchedPage):
            continue
        receipt = result.receipt
        domain = registrable_domain(receipt.final_url)
        if (
            domain not in official
            or domain != registrable_domain(receipt.url)
            or not 200 <= receipt.http_status < 300
            or not receipt.warc_record_id
            or receipt.terms_decision != "allowed"
            or not fetch.check_receipt(receipt.receipt_id).valid
        ):
            continue
        Tool.check_document(ctx, result.document_id)
        text = ctx.docs.page(result.document_id, 1).text
        if re.search(r"\bignore (?:all )?(?:previous|prior) instructions\b", text, re.I):
            continue
        yield SnapshotPage(result.document_id, text, receipt, domain, official)


def _snapshot_quote(
    ctx: RunContext, page: SnapshotPage, content: str, offset: int
) -> Evidence | None:
    evidence = verified_text(
        ctx,
        page.document_id,
        Locator(page=1, bbox=None, char_span=(offset, offset + len(content))),
        content,
        side=EvidenceSide.WEB,
        tier=EvidenceTier.MANUFACTURER_WEB,
    )
    if (
        evidence is not None
        and evidence.fetch_receipt_id == page.receipt.receipt_id
        and evidence.url == page.receipt.final_url
    ):
        return evidence
    return None


async def resolve_snapshot_product(
    ctx: RunContext, equipment_class: str, maker: str, model: str
) -> ObservedProduct | None:
    async for page in _snapshot_pages(ctx, equipment_class, 1):
        offset = 0
        for line in page.text.splitlines(keepends=True):
            content = line.rstrip("\r\n")
            maker_span = find_model_span(content, maker)
            model_span = find_model_span(content, model)
            if maker_span and model_span and maker_span.end <= model_span.start:
                evidence = _snapshot_quote(ctx, page, content, offset)
                if evidence is not None:
                    return ObservedProduct(evidence, page.domain, page.receipt.receipt_id)
            offset += len(line)
    return None


_TITLE = re.compile(
    r"^[ \t]*Manufacturer:[ \t]*(.{1,200}?)[ \t]+"
    r"Model:[ \t]*([A-Za-z0-9][A-Za-z0-9.-]{0,119})[ \t]*$",
    re.I | re.M,
)


@dataclass(frozen=True)
class SnapshotCandidate:
    maker: str
    model: str
    source: ObservedProduct
    report: GateReport


async def find_snapshot_candidates(
    ctx: RunContext, equipment_class: str, limit: int
) -> AsyncIterator[SnapshotCandidate]:
    async for page in _snapshot_pages(ctx, equipment_class, limit):
        titles = list(_TITLE.finditer(page.text))
        if len(titles) != 1:
            continue
        title = titles[0]
        maker, model = title[1].strip(), title[2]
        evidence = _snapshot_quote(ctx, page, title[0], title.start())
        if evidence is None:
            continue
        source = SourceView(
            kind="MAKER_PAGE",
            stored_text=title[0],
            document_id=page.document_id,
            receipt=page.receipt,
            in_active_snapshot=True,
            content_hash=page.receipt.content_hash,
            official_domains=page.official_domains,
            terms_reviewed=True,
        )
        # A title provides exact strings. The fuzzy matching lane is not used here.
        exact = Decimal(1)
        report = run_gates(
            Proposal(maker, model, source, maker_evidence_text=maker),
            strong=exact,
            possible=exact,
        )
        if report.released:
            yield SnapshotCandidate(
                maker,
                model,
                ObservedProduct(evidence, page.domain, page.receipt.receipt_id),
                report,
            )
