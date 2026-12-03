"""Run deterministic form recognition, security checks, and field extraction."""

from collections.abc import Sequence

from amber.core.contract import Locator, StrictModel
from amber.core.contract.tasks.prequal import DocClass, FormFamily
from amber.core.ingest import load_ingest_config, scan_issues
from amber.core.specialist import RunContext
from amber.core.tools import Tool
from amber.specialists.prequal.prepass.acroform import acroform_extract
from amber.specialists.prequal.prepass.alteration import AlterationSignal, detect_alteration_signals
from amber.specialists.prequal.prepass.anchors import FieldCandidate, anchor_extract
from amber.specialists.prequal.prepass.classify_guess import FormLayout, classify_form
from amber.specialists.prequal.prepass.endorsement import (
    ExecutedProjectContract,
    NamedEndorsement,
    executed_project_contract,
    named_endorsement,
)
from amber.specialists.prequal.prepass.injection import InstructionHit, locate_instructions
from amber.specialists.prequal.prepass.policy_rows import (
    PolicyRow,
    policy_rows,
    summary_policy_rows,
)


class PrepassResult(StrictModel):
    document_id: str
    document_version_hash: str
    doc_class_guess: DocClass | None
    form_family: FormFamily | None
    form_edition: str | None
    candidates: tuple[FieldCandidate, ...]
    policy_rows: tuple[PolicyRow, ...] = ()
    endorsement: NamedEndorsement | None = None
    executed_contract: ExecutedProjectContract | None = None
    instruction_hits: tuple[InstructionHit, ...]
    hidden_text_hits: tuple[Locator, ...]
    alteration_signals: tuple[AlterationSignal, ...] = ()
    pages_total: int
    pages_failed: int
    quarantined: bool


def run_prepass(ctx: RunContext, document_id: str, layouts: Sequence[FormLayout]) -> PrepassResult:
    Tool.check_document(ctx, document_id)
    document = ctx.docs.document(document_id)
    count = ctx.docs.page_count(document_id)
    parsed = [ctx.docs.page(document_id, page) for page in range(1, count + 1)]
    pages = [page.text for page in parsed]
    layout, edition = classify_form(pages, layouts)
    hits = tuple(
        hit for number, page in enumerate(pages, 1) for hit in locate_instructions(page, number)
    )
    issues = (
        scan_issues(document, ctx.docs.open_original(document_id), load_ingest_config())
        if document.path is not None
        else ()
    )
    hidden = tuple(
        Locator(page=issue.page_no, bbox=issue.bbox)
        for issue in issues
        if issue.kind == "hidden_text_present"
    )
    unavailable = {issue.page_no for issue in issues if issue.kind == "page_unreadable"}
    quarantined = bool(hits or hidden)
    candidates: tuple[FieldCandidate, ...] = ()
    alterations: tuple[AlterationSignal, ...] = ()
    policy_lines: tuple[PolicyRow, ...] = ()
    endorsement = None
    executed_contract = None
    if layout is not None and edition is not None and not quarantined:
        spec = layout.editions[edition]
        anchors = anchor_extract(ctx, document_id, layout.form_family, spec.anchors)
        widgets = (
            acroform_extract(ctx, document_id, layout.form_family, spec.widgets)
            if spec.widgets
            else ()
        )
        selected: dict[tuple[str, int, tuple[int, int] | None], FieldCandidate] = {}
        for candidate in (*widgets, *anchors):
            locator = candidate.locator
            if locator.page not in unavailable:
                selected.setdefault((candidate.field, locator.page, locator.char_span), candidate)
        candidates = tuple(selected.values())
        if layout.form_family == "coi_liability_cert":
            policy_lines = tuple(
                row
                for page in parsed
                if page.page_no not in unavailable and page.route == "text"
                for table in page.tables
                for row in policy_rows(document_id, table)
            )
            if not policy_lines:
                policy_lines = tuple(
                    row
                    for page in parsed
                    if page.page_no not in unavailable
                    for row in summary_policy_rows(document_id, page)
                )
        policy_fields = tuple(
            field
            for row in policy_lines
            for field in (
                row.label,
                row.expiration,
                row.number,
                *row.limits.values(),
                row.additional_insured,
                row.coverage_trigger,
                row.per_project_aggregate,
            )
            if field is not None
        )
        alterations = tuple(
            signal
            for page in parsed
            for signal in detect_alteration_signals(page, (*candidates, *policy_fields))
        )
        if alterations:
            candidates = ()
            policy_lines = ()
            quarantined = True
    if layout is None and not quarantined and not unavailable and len(parsed) == 1:
        endorsement = named_endorsement(document_id, parsed[0])
        if endorsement is not None:
            alterations = detect_alteration_signals(
                parsed[0],
                (
                    endorsement.insured,
                    endorsement.policy_number,
                    endorsement.policy_type,
                    endorsement.holder,
                    endorsement.effective,
                    endorsement.expiration,
                    endorsement.grant,
                    *((endorsement.condition,) if endorsement.condition is not None else ()),
                ),
            )
            if alterations:
                endorsement = None
                quarantined = True
        else:
            executed_contract = executed_project_contract(document_id, parsed[0])
            if executed_contract is not None:
                alterations = detect_alteration_signals(parsed[0], executed_contract.fields())
                if alterations:
                    executed_contract = None
                    quarantined = True
    return PrepassResult(
        document_id=document_id,
        document_version_hash=document.document_version_hash,
        doc_class_guess=(
            DocClass.insurance_endorsement if endorsement else layout.doc_class if layout else None
        ),
        form_family=layout.form_family if layout else None,
        form_edition=edition,
        candidates=candidates,
        policy_rows=policy_lines,
        endorsement=endorsement,
        executed_contract=executed_contract,
        instruction_hits=hits,
        hidden_text_hits=hidden,
        alteration_signals=alterations,
        pages_total=count,
        pages_failed=len(unavailable),
        quarantined=quarantined,
    )
