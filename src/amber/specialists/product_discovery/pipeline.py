"""Deterministic product identity and substitution preflight."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from typing import Any, cast

from amber.core.agent import CLAIMS, AgentClaim, PipelineSpec, Step, UnitState
from amber.core.contract import CheckRun, Confidence, DataClass, Evidence, Finding, OpenItem, ids
from amber.core.contract.registries import OpenItemReason
from amber.core.contract.tasks.product_discovery import (
    CandidateByProduct,
    CandidateByText,
    CandidateProductPayload,
    CandidateVerificationPayload,
    ClaimOnlyCertificationPayload,
    CompareCandidatesTask,
    FindAlternativesTask,
    GateResultModel,
    HumanLookupRequiredPayload,
    InjectionQuarantinedPayload,
    MatrixCellPayload,
    OfferedValue,
    PdEvidenceConflictPayload,
    RequirementExtractedPayload,
    ResolveProductTask,
    SpecifiedProductIdentityPayload,
    SpecValue,
    SubstitutionClausePayload,
)
from amber.core.evidence import ScopeViolation as EvidenceScopeViolation
from amber.core.specialist import RunContext
from amber.core.store import ScopeViolation

from .config import PdConfig, load_config
from .domain.cells import compute_cell
from .domain.clause import reconcile
from .domain.identity import product_id
from .domain.normalize import find_model_span, normalize_text
from .findings import FindingFactory
from .open_items import evidence_open_item
from .repo import ProductDiscoveryRepo
from .tools import (
    QuarantineSignal,
    SearchUnavailable,
    SourcedOffer,
    SourcedRequirement,
    classify_clause,
    discovery_query,
    find_snapshot_candidates,
    forwarded_requirements,
    inline_requirements,
    labelled_identity,
    located_clauses,
    mention_terms,
    proposed_candidate_for,
    quarantine_reason,
    read_offers,
    resolve_datasheet,
    resolve_snapshot_product,
)

_CONFIDENCE = Confidence(
    band="medium", kind="extraction", calibration="uncalibrated", method="product_document_text"
)


def _quarantine(
    state: UnitState, ctx: RunContext, document_id: str, signal: QuarantineSignal
) -> None:
    if any(
        check.check_id == "A1-H8" and check.location == document_id for check in state.checks_run
    ):
        return
    state.checks_run.append(
        CheckRun(
            check_id="A1-H8",
            result="fail",
            location=document_id,
            message="The source was quarantined during document screening.",
        )
    )
    finding_ids: list[str] = []
    if evidence := signal.evidence:
        payload = InjectionQuarantinedPayload(document_id=document_id, reason=signal.reason)
        finding = FindingFactory().build(
            "injection_quarantined",
            payload.model_dump(mode="json"),
            statement="The source was quarantined by the document security check.",
            confidence=_CONFIDENCE,
            evidence_ids=[evidence.evidence_id],
        )
        state.evidence[evidence.evidence_id] = evidence
        state.findings.append(
            finding.model_copy(
                update={
                    "values": [
                        value.model_copy(update={"evidence_ids": []}) for value in finding.values
                    ]
                }
            )
        )
        finding_ids.append(finding.finding_id)
    state.open_items.append(
        OpenItem(
            open_item_id="OI-" + ids.digest26([ctx.run_id, document_id, "A1-H8"]),
            reason_code=OpenItemReason.REVIEW_CHALLENGE,
            needed="Review the quarantined product discovery source.",
            from_role="security_reviewer",
            question="Can a clean source be supplied?",
            answer_schema={"document_id": "string"},
            blocking=True,
            deadline=None,
            finding_ids=finding_ids,
            owner_role="security_reviewer",
        )
    )


def _emit_candidate_from_datasheet(
    ctx: RunContext,
    state: UnitState,
    *,
    doc_id: str,
    maker_text: str,
    model_text: str,
    gate_prefix: str = "compare",
) -> Finding | None:
    doc_record = ctx.docs.document(doc_id)
    if doc_record.scope_id not in ctx.scope_ids:
        raise EvidenceScopeViolation(f"Document {doc_id} is outside candidate scope")
    evidence = resolve_datasheet(
        ctx,
        [doc_id],
        maker_text,
        model_text,
        on_quarantine=lambda qdoc, reason: _quarantine(state, ctx, qdoc, reason),
    )
    if evidence is None:
        return None
    maker = normalize_text(maker_text)
    ident = product_id(maker, model_text, None)
    payload = CandidateProductPayload(
        product_id=ident,
        product_version=doc_record.document_version_hash,
        maker_entity_text=maker_text,
        model=model_text,
        identity_status="VERIFIED_USER_DOCUMENT",
        verify_span_evidence_id=evidence.evidence_id,
        source_kind="USER_DOCUMENT",
        source_document_id=doc_id,
        gate_report_ref=f"blob://{gate_prefix}/{ident}",
    )
    finding = FindingFactory().build(
        "candidate_product",
        payload.model_dump(mode="json"),
        statement="The supplied candidate datasheet states the maker and model.",
        confidence=_CONFIDENCE,
        evidence_ids=[evidence.evidence_id],
    )
    state.evidence[evidence.evidence_id] = evidence
    state.findings.append(
        finding.model_copy(
            update={
                "values": [
                    value
                    if value.field in {"maker_entity_text", "model"}
                    else value.model_copy(update={"evidence_ids": []})
                    for value in finding.values
                ]
            }
        )
    )
    return finding


def _compare_by_text(ctx: RunContext, state: UnitState, ref: CandidateByText) -> Finding | None:
    return _emit_candidate_from_datasheet(
        ctx,
        state,
        doc_id=ref.datasheet_document_id,
        maker_text=ref.maker_text,
        model_text=ref.model_text,
        gate_prefix="compare",
    )


def _compare_by_product(
    ctx: RunContext, state: UnitState, ref: CandidateByProduct
) -> Finding | None:
    task = state.data
    origin_ids = (
        task.origin_finding_ids
        if isinstance(task, FindAlternativesTask | CompareCandidatesTask)
        else ()
    )
    upstream_payload: CandidateProductPayload | None = None
    for finding_id in dict.fromkeys(origin_ids):
        try:
            upstream = ctx.findings.get(finding_id)
        except KeyError:
            continue
        if (
            upstream.type == "product_discovery.candidate_product"
            and upstream.payload.get("product_id") == ref.product_id
        ):
            upstream_payload = CandidateProductPayload.model_validate(upstream.payload)
            break
    doc_id = upstream_payload.source_document_id if upstream_payload else None
    maker_text = upstream_payload.maker_entity_text if upstream_payload else None
    model_text = upstream_payload.model if upstream_payload else None

    if doc_id is None:
        try:
            repo = ctx.store.repo(ProductDiscoveryRepo)
        except (AttributeError, KeyError, NotImplementedError, TypeError):
            repo = None
        if repo is not None:
            for sid in sorted(ctx.scope_ids):
                rec = repo.load_candidate_by_product(ref.product_id, scope_id=sid)
                if rec is not None and isinstance(rec.get("source_document_id"), str):
                    doc_id = cast("str", rec["source_document_id"])
                    break

    if doc_id and maker_text and model_text:
        return _emit_candidate_from_datasheet(
            ctx,
            state,
            doc_id=doc_id,
            maker_text=maker_text,
            model_text=model_text,
            gate_prefix="product",
        )
    if doc_id:
        doc_record = ctx.docs.document(doc_id)
        if doc_record.scope_id not in ctx.scope_ids:
            raise EvidenceScopeViolation(f"Document {doc_id} is outside candidate scope")
        if reason := quarantine_reason(ctx, doc_id):
            _quarantine(state, ctx, doc_id, reason)
            return None
        if ctx.docs.page_count(doc_id) >= 1:
            page_text = ctx.docs.page(doc_id, 1).text
            if (labelled := labelled_identity(page_text)) is not None:
                return _emit_candidate_from_datasheet(
                    ctx,
                    state,
                    doc_id=doc_id,
                    maker_text=labelled[0],
                    model_text=labelled[1],
                    gate_prefix="product",
                )
            matched = re.search(
                r"^(?P<maker>.+?)\s+Model\s+(?P<model>[A-Za-z0-9_-]+)", page_text, re.M | re.I
            )
            if matched is not None:
                return _emit_candidate_from_datasheet(
                    ctx,
                    state,
                    doc_id=doc_id,
                    maker_text=matched.group("maker").strip(),
                    model_text=matched.group("model").strip(),
                    gate_prefix="product",
                )

    state.checks_run.append(
        CheckRun(
            check_id="PD-PRODUCT-RESOLVE",
            result="fail",
            location=ref.product_id,
            message=(
                f"Stored candidate product {ref.product_id} has no readable in-scope datasheet."
            ),
        )
    )
    reason = OpenItemReason.DOCUMENT_MISSING
    state.open_items.append(
        evidence_open_item(
            "OI-" + ids.digest26([ctx.run_id, ref.product_id, reason]),
            reason,
            needed=f"Supply an in-scope datasheet for candidate product {ref.product_id}.",
            question=f"Where is the datasheet for candidate product {ref.product_id}?",
            owner="spec_author",
            blocking=False,
            finding_ids=[],
        )
    )
    return None


async def _find_preflight(ctx: RunContext, state: UnitState) -> None:
    task = state.data
    if not isinstance(task, FindAlternativesTask | CompareCandidatesTask):
        raise TypeError("Product discovery task is missing")
    docs = list(task.division01_document_ids)
    substitution = task.substitution_context
    if substitution and substitution.clause_document_id:
        docs.insert(0, substitution.clause_document_id)
    if task.spec_ref:
        docs.append(task.spec_ref.document_id)
    clean: list[str] = []
    for document_id in dict.fromkeys(docs):
        if document_id not in ctx.request.document_ids:
            raise ScopeViolation("Product evidence must be listed on the request")
        if reason := quarantine_reason(ctx, document_id):
            _quarantine(state, ctx, document_id, reason)
        else:
            clean.append(document_id)
    clauses = tuple(located_clauses(ctx, clean))
    if not clauses:
        return
    order = {"SOLE_SOURCE": 3, "NOT_PERMITTED": 3, "OR_EQUAL_ONLY": 2, "PERMITTED_WITH_REQUEST": 1}
    span, evidence = max(clauses, key=lambda pair: order.get(pair[0].keyword_outcome, 0))
    keyword = span.keyword_outcome
    restrictive = keyword in {"NOT_PERMITTED", "SOLE_SOURCE"}
    proposed = keyword if restrictive else await classify_clause(ctx, span, evidence)
    reconciled = reconcile(proposed, keyword)
    disagreement = reconciled.disagree or reconciled.outcome != keyword
    payload = SubstitutionClausePayload(
        document_id=span.document_id,
        phase=substitution.phase if substitution else None,
        outcome=reconciled.outcome,
        keyword_outcome=keyword,
        rule_id="PD-C1" if disagreement else "A1-H1",
    )
    finding = FindingFactory().build(
        "substitution_clause",
        {**payload.model_dump(mode="json"), "item_id": task.item_id},
        statement=(
            "The cited clause restricts substitutions."
            if restrictive
            else "The cited clause describes conditions for considering substitutions."
        ),
        confidence=_CONFIDENCE,
        evidence_ids=[evidence.evidence_id],
    )
    _publish(state, finding, [evidence])
    if disagreement:
        reason = OpenItemReason.SUBSTITUTION_CLAUSE
        state.open_items.append(
            evidence_open_item(
                "OI-" + ids.digest26([ctx.run_id, finding.finding_id, reason]),
                reason,
                needed="Confirm the applicable substitution procedure.",
                question="Which substitution conditions apply for this item?",
                owner="engineer_of_record",
                blocking=True,
                finding_ids=[finding.finding_id],
            )
        )


def _clause_holds(state: UnitState) -> bool:
    return any(
        found.type == "product_discovery.substitution_clause"
        and (
            found.payload.get("rule_id") == "PD-C1"
            or found.payload.get("outcome") in ("NOT_PERMITTED", "SOLE_SOURCE")
        )
        for found in state.findings
    )


async def _resolve_product(ctx: RunContext, state: UnitState) -> None:
    task = state.data
    if not isinstance(task, ResolveProductTask):
        raise TypeError("Product identity task is missing")
    factory = FindingFactory()

    def quarantined(document_id: str, signal: QuarantineSignal) -> None:
        _quarantine(state, ctx, document_id, signal)

    for mention in task.mentions:
        terms = mention_terms(ctx, mention, on_quarantine=quarantined)
        if terms is None:
            _need_datasheet(ctx, state, mention.mention_id)
            continue
        evidence = resolve_datasheet(
            ctx,
            task.datasheet_document_ids,
            terms.maker,
            terms.model,
            on_quarantine=quarantined,
        )
        if evidence is None:
            fallback = [
                document_id
                for document_id in ctx.request.document_ids
                if document_id != mention.source_ref.document_id
                and document_id not in task.datasheet_document_ids
            ]
            evidence = resolve_datasheet(
                ctx,
                fallback,
                terms.maker,
                terms.model,
                on_quarantine=quarantined,
                labelled_title_only=True,
            )
        observed = (
            await resolve_snapshot_product(
                ctx,
                task.equipment_class,
                terms.maker,
                terms.model,
                on_quarantine=quarantined,
            )
            if evidence is None
            else None
        )
        if observed is not None:
            evidence = observed.evidence
        proved = evidence is not None
        if not proved:
            _need_datasheet(ctx, state, mention.mention_id)
            evidence = terms.evidence
        if evidence is None:
            continue
        payload = SpecifiedProductIdentityPayload(
            mention_id=mention.mention_id,
            maker_text=terms.maker,
            model_text=terms.model,
            product_id=product_id(normalize_text(terms.maker), terms.model, None)
            if proved
            else None,
            source_kind="MAKER_PAGE" if observed else "USER_DOCUMENT",
            source_document_id=evidence.document_id,
            maker_domain=observed.maker_domain if observed else None,
            fetch_receipt_id=observed.receipt_id if observed else None,
            identity_status=("VERIFIED_MAKER_DOMAIN" if observed else "VERIFIED_USER_DOCUMENT")
            if proved
            else None,
        )
        finding = factory.build(
            "specified_product_identity",
            payload.model_dump(mode="json"),
            statement=(
                "The verified source names this maker and model."
                if proved
                else "The source names the stated product and its identity still needs a datasheet."
            ),
            confidence=_CONFIDENCE,
            evidence_ids=[evidence.evidence_id],
        )
        state.evidence[evidence.evidence_id] = evidence
        state.findings.append(
            finding.model_copy(
                update={
                    "values": [
                        value
                        if value.field in {"maker_text", "model_text"}
                        else value.model_copy(update={"evidence_ids": []})
                        for value in finding.values
                    ]
                }
            )
        )


def _need_datasheet(
    ctx: RunContext, state: UnitState, mention_id: str, *, blocking: bool = True
) -> None:
    state.open_items.append(
        evidence_open_item(
            "OI-" + ids.digest26([ctx.run_id, mention_id, "A1-H2"]),
            OpenItemReason.DOCUMENT_MISSING,
            needed="Provide a datasheet with the maker and exact ordering code.",
            question="Which document independently identifies the stated product?",
            owner="procurement_lead",
            blocking=blocking,
            finding_ids=[],
        )
    )


async def _resolve_basis(ctx: RunContext, state: UnitState) -> None:
    task = state.data
    if (
        not isinstance(task, FindAlternativesTask)
        or not task.specified_product
        or _clause_holds(state)
        or state.open_items
    ):
        return
    specified = task.specified_product

    def quarantined(document_id: str, signal: QuarantineSignal) -> None:
        _quarantine(state, ctx, document_id, signal)

    supplied = specified.datasheet_document_id
    excluded = set(task.division01_document_ids)
    if task.spec_ref:
        excluded.add(task.spec_ref.document_id)
    if task.substitution_context and task.substitution_context.clause_document_id:
        excluded.add(task.substitution_context.clause_document_id)
    documents = (
        [supplied] if supplied else [doc for doc in ctx.request.document_ids if doc not in excluded]
    )
    evidence = resolve_datasheet(
        ctx,
        documents,
        specified.maker_text,
        specified.model_text,
        on_quarantine=quarantined,
        labelled_title_only=not supplied,
    )
    observed = None
    if evidence is None and not state.open_items:
        try:
            observed = await resolve_snapshot_product(
                ctx,
                task.equipment_class,
                specified.maker_text,
                specified.model_text,
                on_quarantine=quarantined,
            )
        except SearchUnavailable:
            observed = None  # The alternatives search reports a persistent outage.
        if observed:
            evidence = observed.evidence
    variant = specified.variant_text
    if evidence is None or (
        variant and find_model_span(evidence.quote, f"Variant: {variant}") is None
    ):
        _need_datasheet(ctx, state, task.item_id, blocking=False)
        return
    payload = SpecifiedProductIdentityPayload(
        maker_text=specified.maker_text,
        model_text=specified.model_text,
        variant_text=variant,
        product_id=product_id(normalize_text(specified.maker_text), specified.model_text, variant),
        source_kind="MAKER_PAGE" if observed else "USER_DOCUMENT",
        source_document_id=evidence.document_id,
        identity_status="VERIFIED_MAKER_DOMAIN" if observed else "VERIFIED_USER_DOCUMENT",
        fetch_receipt_id=observed.receipt_id if observed else None,
        maker_domain=observed.maker_domain if observed else None,
    )
    finding = FindingFactory().build(
        "specified_product_identity",
        payload.model_dump(mode="json"),
        statement="The cited datasheet identifies the specified product.",
        confidence=_CONFIDENCE,
        evidence_ids=[evidence.evidence_id],
    )
    _publish(state, finding, [evidence])


async def _find_alternatives(ctx: RunContext, state: UnitState) -> None:
    try:
        await _search_alternatives(ctx, state)
    except SearchUnavailable:
        state.checks_run.append(
            CheckRun(
                check_id="PD-S3",
                result="fail",
                location="search",
                message="The search source is unavailable after gateway retries.",
            )
        )


async def _search_alternatives(ctx: RunContext, state: UnitState) -> None:
    task = state.data
    if not isinstance(task, FindAlternativesTask):
        raise TypeError("Product discovery task is missing")
    if (
        _clause_holds(state)
        or any(check.check_id == "A1-H8" for check in state.checks_run)
        or (
            task.search.source_tiers_allowed
            and "manufacturer_web" not in task.search.source_tiers_allowed
        )
    ):
        return

    exclude = {normalize_text(name) for name in task.search.exclude_makers}
    include = {normalize_text(name) for name in task.search.include_makers}
    specified = task.specified_product
    factory = FindingFactory()
    seen: set[str] = set()
    plan = state.observations.get("requirements")
    query = (
        discovery_query(task, plan.config, plan.requirements)
        if isinstance(plan, RequirementsPlan)
        else None
    )
    async for candidate in find_snapshot_candidates(
        ctx,
        task.equipment_class,
        2 * task.search.max_candidates,
        on_quarantine=lambda document_id, reason: _quarantine(state, ctx, document_id, reason),
        query=query,
    ):
        maker = normalize_text(candidate.maker)
        model = normalize_text(candidate.model)
        if maker in exclude or (include and maker not in include):
            continue
        if specified and (maker, model) == (
            normalize_text(specified.maker_text),
            normalize_text(specified.model_text),
        ):
            continue
        ident = product_id(maker, candidate.model, None)
        evidence = candidate.source.evidence
        if ident in seen or not evidence.document_id or not evidence.document_version_hash:
            continue
        verification = CandidateVerificationPayload(
            candidate_ref=ident,
            maker_text_hash=sha256(maker.encode()).hexdigest(),
            model_text=candidate.model,
            fetch_receipt_id=candidate.source.receipt_id,
            gates=list(candidate.report.gates),
            identity_status=candidate.report.identity_status,
            released=True,
        )
        blob = ctx.blobs.put(verification.model_dump_json().encode(), data_class=DataClass.INTERNAL)
        payload = CandidateProductPayload(
            product_id=ident,
            product_version=evidence.document_version_hash,
            maker_entity_text=candidate.maker,
            maker_domain=candidate.source.maker_domain,
            model=candidate.model,
            identity_status="VERIFIED_MAKER_DOMAIN",
            verify_span_evidence_id=evidence.evidence_id,
            fetch_receipt_id=candidate.source.receipt_id,
            source_kind="MAKER_PAGE",
            source_document_id=evidence.document_id,
            gate_report_ref=blob.ref,
        )
        finding = factory.build(
            "candidate_product",
            payload.model_dump(mode="json"),
            statement="The maker datasheet identifies this product for review.",
            confidence=_CONFIDENCE,
            evidence_ids=[evidence.evidence_id],
        )
        state.evidence[evidence.evidence_id] = evidence
        state.findings.append(
            finding.model_copy(
                update={
                    "values": [
                        value
                        if value.field in {"maker_entity_text", "model"}
                        else value.model_copy(update={"evidence_ids": []})
                        for value in finding.values
                    ]
                }
            )
        )
        seen.add(ident)
        if len(seen) == task.search.max_candidates:
            return


_CONFIG = Path(__file__).resolve().parents[4] / "config"
_NUMERIC_RULES = {
    ">=": "CELL-NUM-GE",
    ">": "CELL-NUM-GT",
    "<=": "CELL-NUM-LE",
    "<": "CELL-NUM-LT",
    "=": "CELL-NUM-EQ",
    "range": "CELL-NUM-RANGE",
}


@dataclass(frozen=True)
class RequirementsPlan:
    config: PdConfig
    requirements: tuple[SourcedRequirement, ...]


async def _load_requirements(ctx: RunContext, state: UnitState) -> RequirementsPlan | None:
    task = state.data
    if (
        not isinstance(task, FindAlternativesTask | CompareCandidatesTask)
        or _clause_holds(state)
        or state.open_items
    ):
        return None
    config = load_config(_CONFIG)
    if task.requirement_set_id or task.spec_ref is None:
        requirements = forwarded_requirements(ctx, task, config)
    else:
        extracted = await inline_requirements(ctx, task.spec_ref, config)
        requirements = extracted.requirements
        for citation in extracted.unresolved:
            state.evidence[citation.evidence_id] = citation
            state.open_items.append(
                evidence_open_item(
                    "OI-"
                    + ids.digest26([ctx.run_id, citation.evidence_id, "REQUIREMENT_AMBIGUOUS"]),
                    OpenItemReason.REQUIREMENT_AMBIGUOUS,
                    needed="A confirmed interpretation of a requirement in the cited Part 2 text.",
                    question="Which requirement should be used to compare products?",
                    owner="spec_author",
                    blocking=True,
                    finding_ids=[],
                )
            )
    return RequirementsPlan(config, requirements)


def _offered(row: SourcedOffer, candidate: CandidateProductPayload) -> OfferedValue:
    return OfferedValue(
        value=row.offer.value,
        unit_ucum=row.offer.unit,
        condition=row.offer.condition,
        original_string=row.evidence.quote,
        evidence_id=row.evidence.evidence_id,
        document_id=candidate.source_document_id,
        doc_revision_date=candidate.doc_revision_date,
    )


def _publish(state: UnitState, finding: Finding, evidence: Sequence[Evidence]) -> None:
    state.evidence.update((item.evidence_id, item) for item in evidence)
    state.findings.append(
        finding.model_copy(
            update={
                "values": [
                    value.model_copy(update={"evidence_ids": []}) for value in finding.values
                ]
            }
        )
    )


def _matrix_reviews(
    ctx: RunContext,
    state: UnitState,
    factory: FindingFactory,
    finding: Finding,
    cell: MatrixCellPayload,
    candidate: CandidateProductPayload,
    sourced: SourcedRequirement,
    offers: Sequence[SourcedOffer],
) -> None:
    related = [finding.finding_id]
    if cell.status in {"CONFLICT_VALUE", "CONFLICT_CONDITION"}:
        is_value = cell.status == "CONFLICT_VALUE"
        citations = [row.evidence for row in offers]
        sides = [_offered(row, candidate) for row in offers]
        req = sourced.requirement
        if (
            len(sides) == 1
            and sourced.evidence.document_id
            and isinstance(req.value, (Decimal, str))
        ):
            citations.append(sourced.evidence)
            sides.insert(
                0,
                OfferedValue(
                    value=req.value,
                    unit_ucum=req.unit,
                    condition=req.condition,
                    original_string=sourced.evidence.quote,
                    evidence_id=sourced.evidence.evidence_id,
                    document_id=sourced.evidence.document_id,
                ),
            )
        if len(sides) >= 2:
            payload = PdEvidenceConflictPayload(
                requirement_id=cell.requirement_id,
                product_id=cell.product_id,
                kind="VALUE" if is_value else "CONDITION",
                sides=sides,
            )
            conflict = factory.build(
                "evidence_conflict",
                payload.model_dump(mode="json"),
                statement="The cited comparison has conflicting evidence.",
                confidence=_CONFIDENCE,
                evidence_ids=[item.evidence_id for item in citations],
            )
            _publish(state, conflict, citations)
            related.append(conflict.finding_id)
        reason = OpenItemReason.VALUE_CONFLICT if is_value else OpenItemReason.CONDITION_MISMATCH
        state.open_items.append(
            evidence_open_item(
                "OI-" + ids.digest26([ctx.run_id, finding.finding_id, reason]),
                reason,
                needed="Resolve the conflicting comparison evidence.",
                question="Which datasheet value and conditions apply to this product?",
                owner="engineer_of_record",
                blocking=True,
                finding_ids=related,
            )
        )
    if (
        cell.must_match
        and cell.requirement_class == "REQUIRED"
        and cell.status in {"UNKNOWN", "CLAIMED_ONLY"}
    ):
        reason = OpenItemReason.EVIDENCE_INSUFFICIENT
        state.open_items.append(
            evidence_open_item(
                "OI-" + ids.digest26([ctx.run_id, finding.finding_id, reason]),
                reason,
                needed="Provide verified maker evidence for the must-match requirement.",
                question="Which document verifies the stated requirement for this product?",
                owner="procurement_lead",
                blocking=True,
                finding_ids=related,
            )
        )
    if cell.status == "CLAIMED_ONLY" and sourced.requirement.kind == "certification":
        _certification_review(ctx, state, factory, finding, cell, offers)


def _certification_review(
    ctx: RunContext,
    state: UnitState,
    factory: FindingFactory,
    finding: Finding,
    cell: MatrixCellPayload,
    offers: Sequence[SourcedOffer],
) -> None:
    offered = cell.offered_value
    if offered is None or not isinstance(offered.value, str):
        return
    claim = offered.value
    match = re.match(r"^(UL|AHRI)(?=\s|\d|$)", claim, re.I)
    sources = {"UL": "ul_product_iq", "AHRI": "ahri_directory"}
    source_id = sources[match.group(1).upper()] if match else None
    facts = {"requirement_id": cell.requirement_id, "product_id": cell.product_id}
    evidence = next(
        row.evidence for row in offers if row.evidence.evidence_id == offered.evidence_id
    )
    certification = ClaimOnlyCertificationPayload(
        **facts, claimed=claim, lookup_hint=source_id or "Request the issuer's certificate."
    )
    report = factory.build(
        "claim_only_certification",
        certification.model_dump(mode="json"),
        statement="The datasheet states a certification claim.",
        confidence=_CONFIDENCE,
        evidence_ids=[evidence.evidence_id],
    )
    _publish(state, report, [evidence])
    related = [finding.finding_id, report.finding_id]
    if source_id:
        lookup = HumanLookupRequiredPayload(
            **facts,
            source_id=source_id,
            what="Verify the cited certification claim.",
            rule_id="A1-H6",
        )
        lookup_finding = factory.build(
            "human_lookup_required",
            lookup.model_dump(mode="json"),
            statement="This certification claim needs a manual lookup.",
            confidence=_CONFIDENCE,
            evidence_ids=[evidence.evidence_id],
        )
        _publish(state, lookup_finding, [evidence])
        related.append(lookup_finding.finding_id)
    reason = OpenItemReason.HUMAN_LOOKUP_REQUIRED
    state.open_items.append(
        evidence_open_item(
            "OI-" + ids.digest26([ctx.run_id, finding.finding_id, reason]),
            reason,
            needed="Obtain the issuer's certificate for this model.",
            question="Can the issuer verify the certification claim?",
            owner="compliance_reviewer",
            blocking=False,
            finding_ids=related,
        )
    )


async def _compare_candidates(ctx: RunContext, state: UnitState) -> None:
    task = state.data
    if not isinstance(task, CompareCandidatesTask) or _clause_holds(state):
        return
    if state.unit_id.startswith("cand-"):
        idx = int(state.unit_id.removeprefix("cand-"))
        selected = [(idx, task.candidates[idx])] if 0 <= idx < len(task.candidates) else []
    else:
        selected = list(enumerate(task.candidates))
    for _, ref in selected:
        if isinstance(ref, CandidateByText):
            _compare_by_text(ctx, state, ref)
        else:
            _compare_by_product(ctx, state, ref)


def _claim_maker_model(run_id: str, claim: AgentClaim, primary: Evidence) -> tuple[str, str] | None:
    """Recover verified (maker, model) from proposal record or cited evidence quote."""
    recorded = proposed_candidate_for(run_id, primary.evidence_id)
    if recorded is not None:
        return recorded[0][:200], recorded[1][:80]
    quote = (primary.quote or "").strip()
    if (labelled := labelled_identity(quote)) is not None:
        return labelled[0][:200], labelled[1][:80]
    match = re.match(r"^(?P<maker>.+?)\s+Model\s+(?P<model>\S+)$", quote, re.I)
    if match:
        return match.group("maker").strip()[:200], (claim.value or match.group("model")).strip()[
            :80
        ]
    return None


def _ingest_agent_claims(ctx: RunContext, state: UnitState) -> None:
    for check in list(state.checks_run):
        if check.check_id == "AGENT_CLAIM" and check.result == "fail":
            state.checks_run.append(
                CheckRun(
                    check_id="PD-V1",
                    result="fail",
                    location=check.location,
                    message="Caught fabricated claim lacking verified pass-1 evidence.",
                )
            )
            verification = CandidateVerificationPayload(
                candidate_ref=check.location or "agent",
                maker_text_hash=sha256(b"unverified").hexdigest(),
                model_text="unverified",
                fetch_receipt_id=None,
                gates=[
                    GateResultModel.model_validate(
                        {
                            "id": f"PD-V{idx}",
                            "passed": False,
                            "reason": "Caught fabricated claim lacking pass-1 evidence."
                            if idx == 1
                            else "Not evaluated: halted at PD-V1 gate failure.",
                        }
                    )
                    for idx in range(1, 9)
                ],
                identity_status=None,
                released=False,
            )
            ctx.events.emit(
                "domain.product_discovery.candidate_verification",
                verification.model_dump(mode="json"),
            )
    raw_claims = state.observations.get(CLAIMS)
    if not isinstance(raw_claims, list):
        return
    claims_seq = cast("list[Any]", raw_claims)
    seen_docs = {
        str(f.payload.get("source_document_id"))
        for f in state.findings
        if f.type == "product_discovery.candidate_product"
    }
    factory = FindingFactory()
    for claim in claims_seq:
        if not isinstance(claim, AgentClaim):
            continue
        evidences = [
            ev
            for eid in claim.evidence_ids
            if (ev := state.evidence.get(eid)) is not None and ctx.verifier.verify(ev).verified
        ]
        if not evidences:
            continue
        primary = evidences[0]
        doc_id = primary.document_id or ""
        if not doc_id or doc_id in seen_docs:
            continue
        extracted = _claim_maker_model(ctx.run_id, claim, primary)
        if extracted is None:
            continue
        maker, model = extracted
        ident = product_id(normalize_text(maker), model, None)
        payload = CandidateProductPayload(
            product_id=ident,
            product_version=primary.document_version_hash or "sha-agent",
            maker_entity_text=maker,
            model=model,
            identity_status="VERIFIED_USER_DOCUMENT",
            verify_span_evidence_id=primary.evidence_id,
            source_kind="USER_DOCUMENT",
            source_document_id=doc_id,
            gate_report_ref=f"blob://agent/{ident}",
        )
        finding = factory.build(
            "candidate_product",
            payload.model_dump(mode="json"),
            statement="Verified document evidence identifies this product for review.",
            confidence=_CONFIDENCE,
            evidence_ids=[ev.evidence_id for ev in evidences],
        )
        state.evidence.update(
            (ev.evidence_id, ev.model_copy(update={"verified": True})) for ev in evidences
        )
        state.findings.append(
            finding.model_copy(
                update={
                    "values": [
                        value
                        if value.field in {"maker_entity_text", "model"}
                        else value.model_copy(update={"evidence_ids": []})
                        for value in finding.values
                    ]
                }
            )
        )
        seen_docs.add(doc_id)


async def _record_matrix(ctx: RunContext, state: UnitState) -> None:
    task = state.data
    if not isinstance(task, FindAlternativesTask | CompareCandidatesTask):
        return
    candidates = [
        CandidateProductPayload.model_validate(finding.payload)
        for finding in state.findings
        if finding.type == "product_discovery.candidate_product"
    ]
    plan = state.observations.get("requirements")
    if not isinstance(plan, RequirementsPlan):
        return
    config = plan.config
    configured = config.rules.settings.get("near_miss_pct")
    raw = configured.value if configured else None
    near_miss = Decimal(str(raw)) if isinstance(raw, (int, float, str)) else None
    requirements = plan.requirements
    factory = FindingFactory()
    if not task.requirement_set_id and task.spec_ref:
        for sourced in requirements:
            req = sourced.requirement
            payload = RequirementExtractedPayload.model_validate(
                {
                    "requirement_id": req.requirement_id,
                    "parameter": sourced.parameter,
                    "operator": req.operator,
                    "value": req.value,
                    "unit_ucum": req.unit,
                    "condition": req.condition.model_dump(mode="json"),
                    "requirement_class": req.requirement_class,
                    "modal_words": list(sourced.modal_words),
                    "kind": req.kind,
                }
            )
            finding = factory.build(
                "requirement_extracted",
                payload.model_dump(mode="json"),
                statement="The cited specification states this requirement or preference.",
                confidence=_CONFIDENCE,
                evidence_ids=[sourced.evidence.evidence_id],
            )
            state.evidence[sourced.evidence.evidence_id] = sourced.evidence
            state.findings.append(
                finding.model_copy(
                    update={
                        "values": [
                            value.model_copy(update={"evidence_ids": []})
                            for value in finding.values
                        ]
                    }
                )
            )
    for candidate in candidates:
        for sourced in requirements:
            req = sourced.requirement
            offers = await read_offers(ctx, candidate, sourced.parameter, req, config)
            result = compute_cell(
                req, [row.offer for row in offers], near_miss_pct=near_miss, item_id=task.item_id
            )
            if result.status == "NOT_APPLICABLE":
                continue
            offered = None
            matching = (
                next(
                    (
                        row
                        for row in offers
                        if compute_cell(
                            req, [row.offer], near_miss_pct=near_miss, item_id=task.item_id
                        )
                        == result
                    ),
                    None,
                )
                if result.offered_value is not None
                else None
            )
            if matching is not None and result.offered_value is not None:
                offered = _offered(matching, candidate)
            spec = req.value
            payload = MatrixCellPayload(
                product_id=candidate.product_id,
                requirement_id=req.requirement_id,
                status=result.status,
                spec_value=SpecValue.model_validate(
                    {
                        "op": req.operator,
                        "value": list(spec) if isinstance(spec, tuple) else spec,
                        "unit_ucum": req.unit,
                        "condition": req.condition,
                    }
                ),
                offered_value=offered,
                delta_pct=result.delta_pct,
                evidence_level=result.evidence_level,
                comparison_rule_id=result.comparison_rule_id
                or (
                    "A1-H4"
                    if req.kind == "certification"
                    else _NUMERIC_RULES.get(req.operator, "PD-U1")
                    if req.kind == "numeric"
                    else "CELL-ENUM-IN"
                ),
                reason_codes=list(result.reason_codes),
                requirement_class=req.requirement_class,
                must_match=req.must_match,
            )
            citations = (sourced.evidence, *(row.evidence for row in offers))
            finding = factory.build(
                "matrix_cell",
                payload.model_dump(mode="json"),
                statement="The comparison uses the cited requirement and datasheet evidence.",
                confidence=_CONFIDENCE,
                evidence_ids=[evidence.evidence_id for evidence in citations],
            )
            _publish(state, finding, citations)
            _matrix_reviews(ctx, state, factory, finding, payload, candidate, sourced, offers)


FIND_PIPELINE = PipelineSpec(
    steps=(
        Step("gate_clause", _find_preflight),
        Step("requirements", _load_requirements),
        Step("basis", _resolve_basis),
        Step("find_snapshot_candidates", _find_alternatives),
        Step("ingest_agent_claims", _ingest_agent_claims),
        Step("record_matrix", _record_matrix),
    )
)
COMPARE_PIPELINE = PipelineSpec(
    steps=(
        Step("gate_clause", _find_preflight),
        Step("requirements", _load_requirements),
        Step("compare_candidates", _compare_candidates),
        Step("ingest_agent_claims", _ingest_agent_claims),
        Step("record_matrix", _record_matrix),
    )
)
RESOLVE_PIPELINE = PipelineSpec(steps=(Step("resolve_supplied_datasheets", _resolve_product),))
