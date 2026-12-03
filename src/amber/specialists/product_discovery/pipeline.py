"""Deterministic product identity and substitution preflight."""

from decimal import Decimal
from hashlib import sha256
from pathlib import Path

from amber.core.agent import PipelineSpec, Step, UnitState
from amber.core.contract import CheckRun, Confidence, DataClass, OpenItem, ids
from amber.core.contract.registries import OpenItemReason
from amber.core.contract.tasks.product_discovery import (
    CandidateProductPayload,
    CandidateVerificationPayload,
    FindAlternativesTask,
    InjectionQuarantinedPayload,
    MatrixCellPayload,
    OfferedValue,
    RequirementExtractedPayload,
    ResolveProductTask,
    SpecifiedProductIdentityPayload,
    SpecValue,
    SubstitutionClausePayload,
)
from amber.core.specialist import RunContext
from amber.core.store import ScopeViolation

from .config import load_config
from .domain.cells import compute_cell
from .domain.identity import product_id
from .domain.normalize import normalize_text
from .findings import FindingFactory
from .tools import (
    QuarantineSignal,
    SearchUnavailable,
    blocking_clause,
    find_snapshot_candidates,
    forwarded_requirements,
    inline_requirements,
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


def _find_preflight(ctx: RunContext, state: UnitState) -> None:
    task = state.data
    if not isinstance(task, FindAlternativesTask):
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
    blocked = blocking_clause(ctx, clean)
    if blocked is None:
        return
    span, evidence = blocked
    payload = SubstitutionClausePayload(
        document_id=span.document_id,
        phase=substitution.phase if substitution else None,
        outcome=span.keyword_outcome,
        keyword_outcome=span.keyword_outcome,
        rule_id="A1-H1",
    )
    finding = FindingFactory().build(
        "substitution_clause",
        {**payload.model_dump(mode="json"), "item_id": task.item_id},
        statement="The cited clause restricts substitutions.",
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


async def _resolve_product(ctx: RunContext, state: UnitState) -> None:
    task = state.data
    if not isinstance(task, ResolveProductTask):
        raise TypeError("Product identity task is missing")
    factory = FindingFactory()
    for mention in task.mentions:
        if not mention.maker_text or not mention.model_text:
            continue
        evidence = resolve_datasheet(
            ctx,
            task.datasheet_document_ids,
            mention.maker_text,
            mention.model_text,
            on_quarantine=lambda document_id, reason: _quarantine(state, ctx, document_id, reason),
        )
        observed = (
            await resolve_snapshot_product(
                ctx,
                task.equipment_class,
                mention.maker_text,
                mention.model_text,
                on_quarantine=lambda document_id, reason: _quarantine(
                    state, ctx, document_id, reason
                ),
            )
            if evidence is None
            else None
        )
        if observed is not None:
            evidence = observed.evidence
        if evidence is None:
            continue
        payload = SpecifiedProductIdentityPayload(
            mention_id=mention.mention_id,
            maker_text=mention.maker_text,
            model_text=mention.model_text,
            product_id=product_id(normalize_text(mention.maker_text), mention.model_text, None),
            source_kind="MAKER_PAGE" if observed else "USER_DOCUMENT",
            source_document_id=evidence.document_id,
            maker_domain=observed.maker_domain if observed else None,
            fetch_receipt_id=observed.receipt_id if observed else None,
            identity_status="VERIFIED_MAKER_DOMAIN" if observed else "VERIFIED_USER_DOCUMENT",
        )
        finding = factory.build(
            "specified_product_identity",
            payload.model_dump(mode="json"),
            statement="The supplied datasheet names this maker and model.",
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
        state.findings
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
    async for candidate in find_snapshot_candidates(
        ctx,
        task.equipment_class,
        2 * task.search.max_candidates,
        on_quarantine=lambda document_id, reason: _quarantine(state, ctx, document_id, reason),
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


async def _record_matrix(ctx: RunContext, state: UnitState) -> None:
    task = state.data
    if not isinstance(task, FindAlternativesTask):
        return
    candidates = [
        CandidateProductPayload.model_validate(finding.payload)
        for finding in state.findings
        if finding.type == "product_discovery.candidate_product"
    ]
    if not candidates or not (task.spec_ref or task.origin_finding_ids):
        return
    config = load_config(_CONFIG)
    configured = config.rules.settings.get("near_miss_pct")
    raw = configured.value if configured else None
    near_miss = Decimal(str(raw)) if isinstance(raw, (int, float, str)) else None
    requirements = forwarded_requirements(ctx, task, config)
    factory = FindingFactory()
    if not task.requirement_set_id and task.spec_ref:
        requirements = inline_requirements(ctx, task.spec_ref, config)
        for sourced in requirements:
            req = sourced.requirement
            payload = RequirementExtractedPayload.model_validate(
                {
                    "requirement_id": req.requirement_id,
                    "parameter": sourced.parameter,
                    "operator": req.operator,
                    "value": req.value,
                    "unit_ucum": req.unit,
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
                offered = OfferedValue(
                    value=matching.offer.value,
                    unit_ucum=matching.offer.unit,
                    condition=matching.offer.condition,
                    original_string=matching.evidence.quote,
                    evidence_id=matching.evidence.evidence_id,
                    document_id=candidate.source_document_id,
                    doc_revision_date=candidate.doc_revision_date,
                )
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
            state.evidence.update((evidence.evidence_id, evidence) for evidence in citations)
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


FIND_PIPELINE = PipelineSpec(
    steps=(
        Step("gate_clause", _find_preflight),
        Step("find_snapshot_candidates", _find_alternatives),
        Step("record_matrix", _record_matrix),
    )
)
RESOLVE_PIPELINE = PipelineSpec(steps=(Step("resolve_supplied_datasheets", _resolve_product),))
