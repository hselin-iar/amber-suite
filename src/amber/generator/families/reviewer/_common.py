"""Shared pieces of the reviewer families: source documents, seeded findings, key rows.

The seeded finding is built as data (the generator never imports a producer's tasks module); the
tests validate each payload against that producer's own model.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, cast

from amber.core.contract.base import SpecialistId
from amber.core.contract.evidence import Evidence
from amber.core.contract.finding import Confidence, Finding, Value
from amber.core.contract.ids import evidence_id, finding_id, subject_key
from amber.core.contract.tasks.reviewer import (
    REVIEW_DEFAULT_SEVERITY,
    SPECIALIST_ID,
    CheckKind,
    ReviewCheckKind,
    ReviewFindingsTask,
)
from amber.generator.case import (
    AnswerKey,
    Case,
    CaseDocument,
    Family,
    FamilyParams,
    GoldRow,
    provenance,
)
from amber.generator.render import render_typst

__all__ = [
    "REVIEW_SPECIALIST",
    "REVIEW_TOOL",
    "Layout",
    "Planted",
    "ProducerKind",
    "SeededTarget",
    "SourceDoc",
    "SpanRef",
    "assemble",
    "build_case",
    "case_documents",
    "key_row",
    "render_source",
    "review_target_key",
    "seed_target",
]

REVIEW_SPECIALIST: SpecialistId = SPECIALIST_ID
REVIEW_TOOL = "reviewer.review_findings"
Layout = Literal["prose", "list", "boxed"]
ProducerKind = Literal[
    "compliance_verdict", "leveling_mapping", "prequal_criterion", "lead_time_quote"
]

_LAYOUT_LINE: dict[str, str] = {
    "prose": '#par[#sys.inputs.at("{key}")]',
    "list": '- #sys.inputs.at("{key}")',
    "boxed": '#block(stroke: 0.5pt, inset: 6pt, width: 100%)[#sys.inputs.at("{key}")]',
}


def render_source(layout: Layout, title: str, pages: Sequence[Sequence[str]]) -> bytes:
    """A byte-stable PDF with `title` and one line of text per input line; one page per entry."""
    inputs = {"title": title}
    body: list[str] = ["#set text(ligatures: false)", '= #sys.inputs.at("title")']
    for p, lines in enumerate(pages):
        if p:
            body.append("#pagebreak()")
        for i, line in enumerate(lines):
            key = f"l{p}_{i}"
            inputs[key] = line
            body.append(_LAYOUT_LINE[layout].format(key=key))
    return render_typst("\n\n".join(body) + "\n", inputs=inputs)


@dataclass(frozen=True)
class SourceDoc:
    document_id: str
    file_name: str
    content: bytes


@dataclass(frozen=True)
class SpanRef:
    """One cited quote: `quote` is a verbatim line of page `page` of the document."""

    document_id: str
    page: int
    quote: str
    side: str


@dataclass(frozen=True)
class SeededTarget:
    """The producer finding the reviewer is asked to review (a payload valid for its producer)."""

    type: str
    subject_family: str
    subject_ids: dict[str, Any]
    statement: str
    payload: dict[str, Any]
    values: list[tuple[str, Any]]
    spans: list[SpanRef]


@dataclass(frozen=True)
class Planted:
    """What the reviewer must report. `issue_id` None: a clean control (or, in a case with
    several rows, the unchanged verdict beside a planted row). `verdict` None: the outcome type
    carries no verdict (missing_evidence, review_inconclusive, instruction_text_quoted)."""

    issue_id: str | None
    finding_type: str
    check_kind: CheckKind
    verdict: str | None
    rubric_item: str | None
    dangerous_if_missed: bool = False
    expected_extra: dict[str, Any] = field(default_factory=dict[str, Any])


def _evidence(span: SpanRef, docs: dict[str, CaseDocument], claim: str) -> Evidence:
    doc = docs[span.document_id]
    return Evidence.model_validate(
        {
            "evidence_id": evidence_id(
                {"document_id": span.document_id, "page": span.page, "quote": span.quote}
            ),
            "tier": "document_text",
            "side": span.side,
            "document_id": span.document_id,
            "document_version_hash": doc.sha256,
            "locator": {"page": span.page, "bbox": None},
            "content_hash": "sha256:" + hashlib.sha256(span.quote.encode()).hexdigest(),
            "quote": span.quote,
            "claim_supported": claim,
            "verified": True,
        }
    )


def case_documents(
    family: Family, seed: int, params: FamilyParams, documents: Sequence[SourceDoc]
) -> list[CaseDocument]:
    prov = provenance(family, seed, params)
    return [
        CaseDocument(
            document_id=d.document_id,
            file_name=d.file_name,
            media_type="application/pdf",
            content=d.content,
            provenance=prov,
        )
        for d in documents
    ]


def seed_target(
    target: SeededTarget, docs: Sequence[CaseDocument]
) -> tuple[Finding, list[Evidence]]:
    """The seeded producer finding and the evidence it cites (none when `target.spans` is empty)."""
    by_id = {d.document_id: d for d in docs}
    evidence = [_evidence(s, by_id, target.statement) for s in target.spans]
    evidence_ids = [e.evidence_id for e in evidence]
    finding = Finding(
        finding_id=finding_id(target.type, target.subject_ids, evidence_ids),
        subject_key=subject_key(target.subject_family, target.subject_ids),
        type=target.type,
        statement=target.statement,
        severity="info",
        values=[
            Value(field=name, value=value, evidence_ids=evidence_ids, status="ok")
            for name, value in target.values
        ],
        confidence=Confidence(
            band="high", kind="extraction", calibration="uncalibrated", method="synthetic_seed"
        ),
        evidence_ids=evidence_ids,
        payload=target.payload,
    )
    return finding, evidence


def review_target_key(target_subject_key: str, check_kind: str) -> str:
    """The reviewer's outcome-free key for (target, check kind) (§P.10 answer-key mapping)."""
    return subject_key("review_target", cast("Mapping[str, Any]", [target_subject_key, check_kind]))


def key_row(planted: Planted, row_subject_key: str, fields: Mapping[str, Any]) -> GoldRow:
    """One key row: `fields` names the target(s); `expected` comes from the planted values."""
    expected: dict[str, Any] = {**planted.expected_extra}
    if planted.verdict is not None:
        expected = {"verdict": planted.verdict, **expected}
    if planted.rubric_item is not None:
        expected["rubric_item"] = planted.rubric_item
    severity = (
        None
        if planted.finding_type == "source_mismatch"
        else REVIEW_DEFAULT_SEVERITY[planted.finding_type]
    )
    return GoldRow(
        subject_key=row_subject_key,
        finding_type=planted.finding_type,
        severity=severity,
        fields={**fields, "check_kind": planted.check_kind, "expected": expected},
        planted_issue_id=planted.issue_id,
        dangerous_if_missed=planted.dangerous_if_missed,
    )


def build_case(
    family: Family,
    seed: int,
    params: FamilyParams,
    *,
    case_id: str,
    tool: str,
    case_docs: Sequence[CaseDocument],
    task: Mapping[str, Any],
    seeded: Sequence[tuple[Finding, Sequence[Evidence]]],
    rows: Sequence[GoldRow],
) -> Case:
    """A case whose `request.json` carries the task, the seeded findings and their evidence."""
    prov = provenance(family, seed, params)
    return Case(
        case_id=case_id,
        specialist=REVIEW_SPECIALIST,
        tool=tool,
        family=family.name,
        split=params.split,
        documents=list(case_docs),
        request={
            "task": dict(task),
            "document_ids": [d.document_id for d in case_docs],
            "seed_findings": [f.model_dump(mode="json") for f, _ in seeded],
            "seed_evidence": [e.model_dump(mode="json") for _, evs in seeded for e in evs],
        },
        key=AnswerKey(rows=list(rows), provenance=prov),
        provenance=prov,
    )


def assemble(
    family: Family,
    seed: int,
    params: FamilyParams,
    *,
    case_id: str,
    documents: Sequence[SourceDoc],
    target: SeededTarget,
    planted: Planted,
    extra_rows: Sequence[Planted] = (),
) -> Case:
    """A `reviewer.review_findings` case over one seeded target: documents, `request.json`
    (task + seeded finding and evidence) and one key row per planted outcome."""
    docs = case_documents(family, seed, params, documents)
    finding, evidence = seed_target(target, docs)
    kinds = list(dict.fromkeys(p.check_kind for p in (planted, *extra_rows)))
    task = ReviewFindingsTask(
        target_finding_ids=[finding.finding_id],
        check_kinds=cast("list[ReviewCheckKind]", kinds),
    )
    rows = [
        key_row(
            p,
            review_target_key(finding.subject_key, p.check_kind),
            {"target_finding_id": finding.finding_id},
        )
        for p in (planted, *extra_rows)
    ]
    return build_case(
        family,
        seed,
        params,
        case_id=case_id,
        tool=REVIEW_TOOL,
        case_docs=docs,
        task=task.model_dump(mode="json", exclude_defaults=True),
        seeded=[(finding, evidence)],
        rows=rows,
    )
