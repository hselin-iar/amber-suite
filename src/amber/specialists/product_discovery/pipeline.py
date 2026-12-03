"""Deterministic product identity and substitution preflight."""

from hashlib import sha256

from amber.core.agent import PipelineSpec, Step, UnitState
from amber.core.contract import Confidence, DataClass
from amber.core.contract.tasks.product_discovery import (
    CandidateProductPayload,
    CandidateVerificationPayload,
    FindAlternativesTask,
    ResolveProductTask,
    SpecifiedProductIdentityPayload,
    SubstitutionClausePayload,
)
from amber.core.specialist import RunContext

from .domain.identity import product_id
from .domain.normalize import normalize_text
from .findings import FindingFactory
from .tools import (
    blocking_clause,
    find_snapshot_candidates,
    resolve_datasheet,
    resolve_snapshot_product,
)

_CONFIDENCE = Confidence(
    band="medium", kind="extraction", calibration="uncalibrated", method="product_document_text"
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
    blocked = blocking_clause(ctx, docs)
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
            ctx, task.datasheet_document_ids, mention.maker_text, mention.model_text
        )
        observed = (
            await resolve_snapshot_product(
                ctx, task.equipment_class, mention.maker_text, mention.model_text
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
    task = state.data
    if not isinstance(task, FindAlternativesTask):
        raise TypeError("Product discovery task is missing")
    if state.findings or (
        task.search.source_tiers_allowed
        and "manufacturer_web" not in task.search.source_tiers_allowed
    ):
        return

    exclude = {normalize_text(name) for name in task.search.exclude_makers}
    include = {normalize_text(name) for name in task.search.include_makers}
    specified = task.specified_product
    factory = FindingFactory()
    seen: set[str] = set()
    async for candidate in find_snapshot_candidates(
        ctx, task.equipment_class, 2 * task.search.max_candidates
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


FIND_PIPELINE = PipelineSpec(
    steps=(
        Step("gate_clause", _find_preflight),
        Step("find_snapshot_candidates", _find_alternatives),
    )
)
RESOLVE_PIPELINE = PipelineSpec(steps=(Step("resolve_supplied_datasheets", _resolve_product),))
