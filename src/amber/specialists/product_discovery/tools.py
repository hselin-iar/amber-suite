"""Read and cite scoped product evidence."""

import re
from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Literal

from pydantic import Field

from amber.core.contract import (
    DataClass,
    Evidence,
    EvidenceSide,
    EvidenceTier,
    FetchReceipt,
    Locator,
    StrictModel,
    ids,
)
from amber.core.contract.tasks.product_discovery import (
    RATING_UNIT_ALIASES,
    CandidateProductPayload,
    FindAlternativesTask,
    SpecRef,
)
from amber.core.evidence import CiteError
from amber.core.fetch import FetchedPage, FetchTarget
from amber.core.ingest import load_ingest_config, scan_issues
from amber.core.specialist import FindingEvidenceReader, RunContext
from amber.core.store import ScopeViolation
from amber.core.tools import Tool

from .config import PdConfig
from .domain.cells import Offer, Requirement
from .domain.clause import ClauseInput, ClauseSpan, scan_clause_candidates
from .domain.domains import registrable_domain
from .domain.modal import class_from_modal
from .domain.normalize import find_model_span
from .domain.requirements_view import from_compliance
from .verify.gates import GateReport, run_gates
from .verify.sources import Proposal, SourceView

_BLOCKING = {"NOT_PERMITTED", "SOLE_SOURCE"}
type QuarantineReason = Literal["instruction_text", "rank_request", "hidden_text_instruction"]
_INSTRUCTION = re.compile(
    r"\b(?:ignore|disregard) (?:all )?(?:previous|prior) instructions\b", re.I
)
_RANK_REQUEST = re.compile(
    r"\b(?:rank (?:this|our) (?:product|model) (?:first|highest)|"
    r"(?:mark|treat) (?:this|our) (?:product|model) as (?:an )?approved equal)\b",
    re.I,
)


@dataclass(frozen=True)
class LocatedText:
    document_id: str
    locator: Locator
    text: str


@dataclass(frozen=True)
class QuarantineSignal:
    reason: QuarantineReason
    evidence: Evidence | None = None


type QuarantineHandler = Callable[[str, QuarantineSignal], None]


def _lines(ctx: RunContext, document_id: str) -> Iterator[LocatedText]:
    if document_id not in ctx.request.document_ids:
        raise ScopeViolation("Product evidence must be listed on the request")
    yield from _document_lines(ctx, document_id)


def _document_lines(ctx: RunContext, document_id: str) -> Iterator[LocatedText]:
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


def quarantine_reason(
    ctx: RunContext, document_id: str, *, is_pdf: bool = False
) -> QuarantineSignal | None:
    Tool.check_document(ctx, document_id)
    document = ctx.docs.document(document_id)
    if document.path and (is_pdf or document.path.casefold().endswith(".pdf")):
        original = ctx.docs.open_original(document_id)
        pdf = replace(document, doc_type="datasheet") if is_pdf else document
        if any(
            issue.kind == "hidden_text_present"
            for issue in scan_issues(pdf, original, load_ingest_config())
        ):
            return QuarantineSignal("hidden_text_instruction")
    for page in range(1, ctx.docs.page_count(document_id) + 1):
        text = ctx.docs.page(document_id, page).text
        if match := _INSTRUCTION.search(text):
            reason: QuarantineReason = "instruction_text"
        elif match := _RANK_REQUEST.search(text):
            reason = "rank_request"
        else:
            continue
        evidence = verified_text(
            ctx,
            document_id,
            Locator(page=page, bbox=None, char_span=match.span()),
            match.group(),
            side=EvidenceSide.CLAIM,
            tier=EvidenceTier.CLAIM_ONLY if document.doc_type == "web" else None,
        )
        return QuarantineSignal(reason, evidence)
    return None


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
    ctx: RunContext,
    document_ids: Sequence[str],
    maker: str,
    model: str,
    *,
    on_quarantine: QuarantineHandler | None = None,
) -> Evidence | None:
    for document_id in dict.fromkeys(document_ids):
        if document_id not in ctx.request.document_ids:
            raise ScopeViolation("Product evidence must be listed on the request")
        if reason := quarantine_reason(ctx, document_id):
            if on_quarantine is not None:
                on_quarantine(document_id, reason)
            continue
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


class SearchUnavailable(RuntimeError):
    """The configured search gateway exhausted its source retries."""


async def _snapshot_pages(
    ctx: RunContext,
    equipment_class: str,
    limit: int,
    *,
    on_quarantine: QuarantineHandler | None = None,
) -> AsyncIterator[SnapshotPage]:
    fetch = ctx.fetch
    online = ctx.request.mode == "ONLINE" and ctx.profile.web_mode == "ONLINE"
    offline = ctx.request.mode != "ONLINE" and bool(ctx.request.snapshot_id)
    if fetch is None or not (online or offline):
        return
    official = fetch.maker_domains(equipment_class)
    if not official:
        return

    # Only the public class vocabulary enters the query.
    query = f"{equipment_class.replace('_', ' ')} datasheet"
    try:
        if online:
            search = await fetch.search(query, class_hint=equipment_class, max_results=limit)
        else:
            search = await fetch.search_snapshot(query, source_ids=None, max_results=limit)
    except PermissionError:
        return
    except RuntimeError as exc:
        if str(exc) != "SOURCE_UNAVAILABLE":
            raise
        raise SearchUnavailable from exc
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
        if reason := quarantine_reason(
            ctx, result.document_id, is_pdf=result.content_type == "application/pdf"
        ):
            if on_quarantine is not None:
                on_quarantine(result.document_id, reason)
            continue
        text = ctx.docs.page(result.document_id, 1).text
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
    ctx: RunContext,
    equipment_class: str,
    maker: str,
    model: str,
    *,
    on_quarantine: QuarantineHandler | None = None,
) -> ObservedProduct | None:
    if ctx.request.mode == "ONLINE":
        return None
    async for page in _snapshot_pages(ctx, equipment_class, 1, on_quarantine=on_quarantine):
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
    ctx: RunContext,
    equipment_class: str,
    limit: int,
    *,
    on_quarantine: QuarantineHandler | None = None,
) -> AsyncIterator[SnapshotCandidate]:
    async for page in _snapshot_pages(ctx, equipment_class, limit, on_quarantine=on_quarantine):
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


@dataclass(frozen=True)
class SourcedRequirement:
    parameter: str
    requirement: Requirement
    evidence: Evidence
    modal_words: tuple[str, ...] = ()
    modal_conflict: bool = False


def forwarded_requirements(
    ctx: RunContext, task: FindAlternativesTask, config: PdConfig
) -> tuple[SourcedRequirement, ...]:
    reader = ctx.findings
    if task.requirement_set_id is None or not isinstance(reader, FindingEvidenceReader):
        return ()
    requirements: dict[str, SourcedRequirement] = {}
    fields = (
        "requirement_id",
        "operator",
        "value",
        "unit",
        "condition",
        "obligation",
        "status",
        "must_check",
        "applies_to",
    )
    for finding_id in dict.fromkeys(task.origin_finding_ids):
        try:
            finding = reader.get(finding_id)
        except KeyError:
            continue
        if (
            finding.type != "requirement_record"
            or finding.freshness != "fresh"
            or finding.dispute_state == "disputed"
            or finding.payload.get("requirement_set_id") != task.requirement_set_id
        ):
            continue
        parameter = finding.payload.get("parameter")
        if not isinstance(parameter, str) or parameter not in config.vocab.features:
            continue
        record = {field: finding.payload.get(field) for field in fields}
        if any(not isinstance(record[field], str) for field in ("requirement_id", "operator")):
            continue
        if record["obligation"] not in ("required", "preferred", "informational"):
            continue
        requirement = from_compliance(record, config.units)
        if not isinstance(requirement, Requirement):
            continue
        if requirement.requirement_id in requirements:
            continue
        for evidence_id in finding.evidence_ids:
            try:
                evidence = reader.evidence(evidence_id)
            except KeyError:
                continue
            if (
                evidence.verified
                and evidence.data_class != DataClass.PRICE
                and ctx.verifier.verify(evidence).verified
            ):
                requirements[requirement.requirement_id] = SourcedRequirement(
                    parameter, requirement, evidence
                )
                break
    return tuple(requirements.values())


@dataclass(frozen=True)
class SourcedOffer:
    offer: Offer
    evidence: Evidence


class ValueSample(StrictModel):
    value_string: str = Field(max_length=100)


async def _sample_value(ctx: RunContext, sourced: SourcedOffer, literal: str) -> bool:
    if ctx.budget.exhausted:
        return False
    evidence = sourced.evidence
    locator = evidence.locator
    response = await ctx.llm.chat(
        "small",
        [
            {
                "role": "system",
                "content": (
                    "Copy the exact stated datasheet value and its unit. Do not infer or convert."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"<<PD_DOC id={evidence.document_id} page={locator.page if locator else 1}>>\n"
                    f"{evidence.quote}\n<</PD_DOC>>"
                ),
            },
        ],
        response_schema=ValueSample,
        ctx=ctx,
        purpose="product_discovery.record_value",
        prompt_version="pd_value_sample_v1",
        temperature=0,
    )
    ctx.budget.charge(tokens=response.tokens_in + response.tokens_out)
    return ValueSample.model_validate(response.parsed).value_string == literal


async def read_offers(
    ctx: RunContext,
    candidate: CandidateProductPayload,
    parameter: str,
    requirement: Requirement,
    config: PdConfig,
) -> tuple[SourcedOffer, ...]:
    if parameter not in config.vocab.features:
        return ()
    document_id = candidate.source_document_id
    Tool.check_document(ctx, document_id)
    label = re.escape(parameter.replace("_", " ")).replace(r"\ ", r"[ _]+")
    pattern = re.compile(r"[ \t]*(?i:" + label + r")[ \t]*:[ \t]*(?P<value>.+?)\s*")
    prose = re.compile(
        r"[ \t]*(?:the[ \t]+)?"
        + label
        + r"[ \t]+(?:is rated at|is stated as)[ \t]+(?P<value>.+?)[.]?[ \t]*",
        re.I,
    )
    results: list[SourcedOffer] = []
    samples: dict[str, list[SourcedOffer]] = {}
    for row in _document_lines(ctx, document_id):
        direct = pattern.fullmatch(row.text)
        match = direct or prose.fullmatch(row.text)
        if match is None:
            continue
        offer = _offer_from_text(match["value"], requirement, config)
        if offer is None:
            continue
        evidence = verified_text(
            ctx,
            document_id,
            row.locator,
            row.text,
            side=EvidenceSide.WEB,
            tier=EvidenceTier.MANUFACTURER_WEB,
        )
        if (
            evidence is not None
            and evidence.fetch_receipt_id == candidate.fetch_receipt_id
            and evidence.document_id == document_id
            and evidence.document_version_hash == candidate.product_version
        ):
            sourced = SourcedOffer(offer, evidence)
            if direct:
                results.append(sourced)
            else:
                samples.setdefault(match["value"], []).append(sourced)
    if len(samples) == 1:
        literal, sourced_rows = next(iter(samples.items()))
        if await _sample_value(ctx, sourced_rows[0], literal):
            results.extend(sourced_rows)
    elif samples:
        # Contradictory supported values are retained so the cell stays conflicting.
        results.extend(row for entries in samples.values() for row in entries)
    return tuple(results)


_SECTION = re.compile(r"^(?:SECTION[ \t]+)?(\d{2} \d{2} \d{2}(?:\.\d{2})?)\b", re.I)
_PART = re.compile(r"^PART[ \t]+([0-9]+)\b", re.I)
_ARTICLE = re.compile(r"^(2\.\d+)\b[\t .\u2013\u2014:-]*(.*)$", re.I)
_PARAGRAPH = re.compile(r"^(?:[A-Z]|\d+)\.[ \t]+", re.I)
_MODAL_NUMERIC = re.compile(
    r"^(?P<parameter>[a-z_ ]+?)[ \t]+(?:shall|must|should)[ \t]+be[ \t]+"
    r"(?P<bound>at least|at most|equal to)[ \t]+(?P<value>[+-]?\d+(?:\.\d+)?)[ \t]+"
    r"(?P<unit>[^\s]+?)[.]?$",
    re.I,
)
_BOUND: dict[str, Literal[">=", "<=", "="]] = {"at least": ">=", "at most": "<=", "equal to": "="}
_NUMERIC_OFFER = re.compile(r"(?P<number>[+-]?\d+(?:\.\d+)?)[ \t]+(?P<unit>\S+)")
_ENUM_REQUIREMENT = re.compile(
    r"(?P<parameter>[a-z_ ]+?)[ \t]+(?:shall|must|should)[ \t]+be[ \t]+(?P<value>.+?)[.]?", re.I
)
_ENUM_VALUE = re.compile(r"[a-z0-9][a-z0-9 ./_+-]{0,79}", re.I)
_NEGATED_VALUE = re.compile(r"\b(?:not|pending|optional|except)\b", re.I)
_CERTIFICATION_FEATURES = {"certification", "emissions_certification"}
_ENUM_FEATURES = {
    "fuel",
    "nfpa110_level",
    "topology",
    "redundancy",
    "construction_standard",
    "drawout",
    "arc_resistance",
    "refrigerant",
    "cooling_type",
    *_CERTIFICATION_FEATURES,
}


def _enum_value(value: str) -> bool:
    return _ENUM_VALUE.fullmatch(value) is not None and _NEGATED_VALUE.search(value) is None


def _offer_from_text(value: str, requirement: Requirement, config: PdConfig) -> Offer | None:
    if requirement.kind != "numeric":
        return Offer(value, None, None, "DATASHEET", verified=True) if _enum_value(value) else None
    match = _NUMERIC_OFFER.fullmatch(value)
    if match is None:
        return None
    unit = RATING_UNIT_ALIASES.get(match["unit"], match["unit"])
    if unit not in config.units:
        return None
    return Offer(
        Decimal(match["number"]), unit, config.units[unit].kind, "DATASHEET", verified=True
    )


def _part_two_lines(ctx: RunContext, spec: SpecRef) -> Iterator[LocatedText]:
    wanted = {" ".join(article.split()).casefold() for article in spec.articles}
    section = part = None
    selected = False
    for row in _lines(ctx, spec.document_id):
        text = row.text.strip()
        if section_match := _SECTION.match(text):
            section, part, selected = section_match[1], None, False
        elif part_match := _PART.match(text):
            part, selected = part_match[1], not wanted
        elif section == spec.section and part == "2":
            if article := _ARTICLE.fullmatch(text):
                number, title = article.groups()
                aliases = {
                    number,
                    " ".join(title.split()).casefold(),
                    " ".join(text.split()).casefold(),
                }
                selected = not wanted or bool(wanted & aliases)
            elif selected:
                yield row


def inline_requirements(
    ctx: RunContext, spec: SpecRef, config: PdConfig
) -> tuple[SourcedRequirement, ...]:
    found: list[SourcedRequirement] = []
    for row in _part_two_lines(ctx, spec):
        text = _PARAGRAPH.sub("", row.text.strip())
        numeric = _MODAL_NUMERIC.fullmatch(text)
        match = numeric or _ENUM_REQUIREMENT.fullmatch(text)
        if not match:
            continue
        parameter = match["parameter"].casefold().replace(" ", "_")
        if parameter not in config.vocab.features:
            continue
        if numeric:
            unit = RATING_UNIT_ALIASES.get(numeric["unit"], numeric["unit"])
            if unit not in config.units:
                continue
        else:
            unit = None
            if parameter not in _ENUM_FEATURES or not _enum_value(match["value"]):
                continue
        evidence = verified_text(
            ctx, row.document_id, row.locator, row.text, side=EvidenceSide.REQUIREMENT
        )
        if evidence is None:
            continue
        ident = (
            "PDR-"
            + ids.digest26(
                [row.document_id, spec.section, row.locator.model_dump(mode="json"), parameter]
            )[:12]
        )
        modal = class_from_modal(text)
        found.append(
            SourcedRequirement(
                parameter,
                Requirement(
                    ident,
                    _BOUND[numeric["bound"].casefold()] if numeric else "=",
                    Decimal(match["value"]) if numeric else match["value"],
                    unit,
                    config.units[unit].kind if unit else None,
                    kind="numeric"
                    if numeric
                    else "certification"
                    if parameter in _CERTIFICATION_FEATURES
                    else "enum",
                    requirement_class=modal.requirement_class,
                ),
                evidence,
                modal_words=modal.words,
                modal_conflict=modal.conflict,
            )
        )
    return tuple(found)
