from datetime import date
from typing import Literal

from pydantic import Field

from amber.core.contract import StrictModel
from amber.core.contract.tasks.compliance import Verdict
from amber.specialists.compliance.domain.addenda import AddendumDiff, AddendumMeta, apply, order
from amber.specialists.compliance.models import (
    AddendumOp,
    FindingDraft,
    OpenItemDraft,
    RequirementRecord,
    RuleEffect,
)
from amber.specialists.compliance.rules.ids import SC_1, SC_2, SC_10


class DocumentCurrency(StrictModel):
    document_id: str
    issue_date: date | None = None
    revision_group: str | None = None
    revision_number: int | None = None
    printed_expiry: date | None = None
    requirement_ids: list[str] = Field(default_factory=list)


def apply_sc10(
    requirements: dict[str, RequirementRecord],
    addenda: list[AddendumMeta],
    operations: dict[str, list[AddendumOp]],
) -> tuple[dict[str, RequirementRecord], list[AddendumDiff]]:
    ordered = order(addenda)
    result = dict(requirements)
    diffs: list[AddendumDiff] = []
    for item in ordered:
        updated, item_diffs = apply(result, operations.get(item.document_id, []))
        result = updated
        diffs.extend(item_diffs)
    return result, diffs


def superseded_documents(
    documents: list[DocumentCurrency],
    *,
    latest_addendum_date: date | None,
    as_of: date,
) -> dict[str, Literal["predates_addendum", "newer_revision_registered", "certificate_expired"]]:
    result: dict[
        str, Literal["predates_addendum", "newer_revision_registered", "certificate_expired"]
    ] = {}
    latest_revision: dict[str, int] = {}
    for document in documents:
        if document.revision_group and document.revision_number is not None:
            latest_revision[document.revision_group] = max(
                latest_revision.get(document.revision_group, document.revision_number),
                document.revision_number,
            )
    for document in documents:
        if (
            document.revision_group
            and document.revision_number is not None
            and document.revision_number < latest_revision[document.revision_group]
        ):
            result[document.document_id] = "newer_revision_registered"
        if (
            document.issue_date
            and latest_addendum_date
            and document.issue_date < latest_addendum_date
        ):
            result[document.document_id] = "predates_addendum"
        if document.printed_expiry and document.printed_expiry < as_of:
            result[document.document_id] = "certificate_expired"
    return result


def apply_sc1(
    missing_document_ids: set[str],
    affected_pairs: dict[str, list[str]],
    verdicts: dict[str, Verdict],
) -> RuleEffect:
    from amber.specialists.compliance.rules.verdict import is_downgrade

    overrides: dict[str, Verdict] = {}
    items: list[OpenItemDraft] = []
    for document_id in sorted(missing_document_ids):
        for pair in affected_pairs.get(document_id, []):
            candidate: Verdict = "missing_evidence"
            original = verdicts[pair]
            if original in ("cannot_assess", "missing_evidence"):
                continue
            if not is_downgrade(original, candidate):
                raise ValueError(f"SC-1 would raise verdict for {pair!r}")
            overrides[pair] = candidate
        items.append(
            OpenItemDraft(
                reason_code="DOCUMENT_MISSING",
                needed=document_id,
                from_role="system",
                question="Provide the missing or readable required document.",
                answer_schema={"document_id": "string"},
                blocking=True,
                finding_ids=[],
                owner_role="submittal_reviewer",
            )
        )
    return RuleEffect(rule_id=SC_1, verdict_overrides=overrides, open_items=items)


def apply_sc2(
    documents: list[DocumentCurrency],
    *,
    latest_addendum_date: date | None,
    as_of: date,
) -> RuleEffect:
    superseded = superseded_documents(
        documents,
        latest_addendum_date=latest_addendum_date,
        as_of=as_of,
    )
    findings: list[FindingDraft] = []
    for document in documents:
        cause = superseded.get(document.document_id)
        if cause is None:
            continue
        findings.append(
            FindingDraft(
                type="document_superseded",
                payload={
                    "document_id": document.document_id,
                    "cause": cause,
                    "superseding_ref": None,
                    "affected_requirement_ids": document.requirement_ids,
                    "printed_expiry": document.printed_expiry,
                },
                severity="review",
                evidence_ids=[],
                statement_template_id="document_superseded",
            )
        )
    return RuleEffect(rule_id=SC_2, finding_drafts=findings)


def rule_ids() -> tuple[str, str]:
    return SC_2, SC_10
