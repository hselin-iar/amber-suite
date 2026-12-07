"""Whole-document reading for equipment classes the closed dictionary does not cover.

With no dictionary parameter for the class, the tool loop has nothing to look a requirement up
against and spends its budget re-reading pages. Here code reads every page once, numbers the lines
and asks one structured question per document set; the model only points at line numbers, and code
cites those lines verbatim. Every requirement stays `unmapped`, so no verdict is ever computed from
it: the offered statements are shown beside it for a person to compare.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from amber.core.agent import UnitState
from amber.core.contract import OpenModel
from amber.core.contract.envelope import CheckRun, OpenItem
from amber.core.contract.evidence import Evidence, Locator
from amber.core.contract.ids import canonical_json, digest26
from amber.core.contract.registries import OpenItemReason, RoleAlias
from amber.core.contract.tasks.compliance import Condition, SupplierDocType
from amber.core.evidence import EvidenceError
from amber.core.specialist import RunContext
from amber.specialists.compliance.domain import dictionary, ids
from amber.specialists.compliance.models import (
    ClaimDraft,
    ClaimRecord,
    Identity,
    RequirementDraft,
    RequirementRecord,
    RunState,
)
from amber.specialists.compliance.prompts import COMPLIANCE_PROMPTS
from amber.specialists.compliance.rules.admissibility import rank_and_tier

__all__ = ["dictionary_covers", "extract_claims", "extract_requirements"]

_CHARS_PER_CALL = 12_000
"""Page text sent in one question; a longer document set is asked in several parts."""
_OBLIGATION = re.compile(r"\b(shall|must|minimum|maximum|should|may)\b", re.IGNORECASE)
_DOC_TYPES: dict[str, SupplierDocType] = {"vendor_sheet": "SD-03", "datasheet": "SD-03"}
_REQUIREMENT_SIDE = ("spec", "rfq", "requirement")


class _Requirement(OpenModel):
    line: int
    attribute: str
    value: str


class _Requirements(OpenModel):
    requirements: list[_Requirement]


class _Offer(OpenModel):
    item: int
    line: int
    value: str


class _Offers(OpenModel):
    offers: list[_Offer]


@dataclass(frozen=True)
class _Line:
    document_id: str
    page: int
    start: int
    text: str


def dictionary_covers(equipment_class: str, entries: Sequence[dictionary.DictionaryEntry]) -> bool:
    return any(
        e.equipment_classes == "all" or equipment_class in e.equipment_classes for e in entries
    )


def _unreadable(unit_state: UnitState, ctx: RunContext, document_id: str) -> None:
    record = ctx.docs.document(document_id)
    name = record.version or document_id
    message = (
        f"{name} is an image or scan with no readable text, so this check did not compare it. "
        "Check it by eye or provide a text copy."
    )
    unit_state.checks_run.append(
        CheckRun(check_id="SC-READ", result="skipped", location=document_id, message=message)
    )
    unit_state.open_items.append(
        OpenItem(
            open_item_id="OI-" + digest26([ctx.run_id, document_id, "unreadable"]),
            reason_code=OpenItemReason.EVIDENCE_INSUFFICIENT,
            needed=f"A text copy of {name}, or a check by eye: this check cannot read pictures.",
            from_role=str(ctx.specialist_id),
            question=message,
            answer_schema={},
            blocking=False,
            deadline=None,
            finding_ids=[],
            owner_role="submittal_reviewer",
        )
    )


def _lines(ctx: RunContext, unit_state: UnitState, document_ids: Sequence[str]) -> list[_Line]:
    out: list[_Line] = []
    for document_id in document_ids:
        if ctx.docs.document(document_id).scope_id not in ctx.scope_ids:
            continue
        found = len(out)
        for page_no in range(1, ctx.docs.page_count(document_id) + 1):
            text = ctx.docs.page(document_id, page_no).text
            offset = 0
            for raw in text.splitlines(keepends=True):
                line = raw.strip()
                if line:
                    out.append(_Line(document_id, page_no, offset + raw.index(line), line))
                offset += len(raw)
        if len(out) == found:
            _unreadable(unit_state, ctx, document_id)
    return out


def _parts(lines: Sequence[_Line]) -> list[list[tuple[int, _Line]]]:
    parts: list[list[tuple[int, _Line]]] = []
    size = _CHARS_PER_CALL
    for number, line in enumerate(lines, start=1):
        if size + len(line.text) > _CHARS_PER_CALL:
            parts.append([])
            size = 0
        parts[-1].append((number, line))
        size += len(line.text)
    return parts


async def _ask[T: OpenModel](
    ctx: RunContext,
    unit_state: UnitState,
    prompt_id: str,
    body: dict[str, Any],
    model: type[T],
) -> T:
    prompt = COMPLIANCE_PROMPTS.get(prompt_id)
    unit_state.prompts.append(prompt)
    result = await ctx.llm.chat(
        RoleAlias.MID,
        [
            {"role": "system", "content": prompt.text},
            {"role": "user", "content": canonical_json(body)},
        ],
        response_schema=model,
        ctx=ctx,
        purpose="agent.pass2",
        prompt_version=prompt.tag,
    )
    ctx.budget.charge(tokens=result.tokens_in + result.tokens_out, cost=result.cost_estimate)
    return model.model_validate(result.parsed)


def _cite(ctx: RunContext, unit_state: UnitState, line: _Line, supports: str) -> Evidence | None:
    doc_type = ctx.docs.document(line.document_id).doc_type
    try:
        evidence = ctx.docs.cite(
            line.document_id,
            Locator(page=line.page, bbox=None, char_span=(line.start, line.start + len(line.text))),
            line.text,
            side="requirement" if doc_type in _REQUIREMENT_SIDE else "claim",
            claim_supported=supports,
        )
    except EvidenceError as exc:
        unit_state.checks_run.append(
            CheckRun(
                check_id="SC-READ",
                result="fail",
                location=f"{line.document_id} p.{line.page}",
                message=f"line could not be cited: {exc}"[:300],
            )
        )
        return None
    unit_state.evidence[evidence.evidence_id] = evidence
    return evidence


def _stated(value: str, line: str) -> str:
    """The value only as the cited line prints it; otherwise the whole line. Kept as text: nothing
    is computed from it, and a unit the unit parser cannot read must not fail the run."""
    text = value.strip()
    return text if text and text.casefold() in line.casefold() else line


def _out_of_budget(ctx: RunContext, unit_state: UnitState, what: str) -> bool:
    if not ctx.budget.exhausted:
        return False
    unit_state.checks_run.append(
        CheckRun(
            check_id="SC-READ",
            result="skipped",
            location=unit_state.unit_id,
            message=f"budget spent before every page was read for {what}",
        )
    )
    return True


async def extract_requirements(
    ctx: RunContext, unit_state: UnitState, document_ids: Sequence[str]
) -> None:
    run_state: RunState = unit_state.data
    lines = _lines(ctx, unit_state, document_ids)
    section = str((run_state.task.get("spec_sections") or ["unsectioned 0"])[0])
    seen: set[tuple[int, str]] = set()
    for part in _parts(lines):
        if _out_of_budget(ctx, unit_state, "requirements"):
            return
        answer = await _ask(
            ctx,
            unit_state,
            "list_requirements",
            {
                "equipment_class": run_state.equipment_class,
                "lines": [{"line": n, "text": ln.text} for n, ln in part],
            },
            _Requirements,
        )
        numbered = dict(part)
        for item in answer.requirements:
            line = numbered.get(item.line)
            attribute = item.attribute.strip()
            if line is None or not attribute or (item.line, attribute.casefold()) in seen:
                continue
            seen.add((item.line, attribute.casefold()))
            evidence = _cite(ctx, unit_state, line, f"requirement:{attribute}"[:200])
            if evidence is None:
                continue
            value = _stated(item.value, line.text)
            word = _OBLIGATION.search(line.text)
            article = f"p{line.page}"
            ordinal = len(run_state.requirements) + 1
            req_id = ids.requirement_id(section, article, "UNM", ordinal)
            run_state.requirements[req_id] = RequirementRecord(
                requirement_id=req_id,
                requirement_set_id=run_state.requirement_set_id or "RS-PENDING",
                draft=RequirementDraft(
                    source_kind="spec_part2",
                    section=section,
                    article=article,
                    span_evidence_id=evidence.evidence_id,
                    term=attribute,
                    parameter="unmapped",
                    operator="text_judgment",
                    value=value,
                    unit=None,
                    condition=Condition(),
                    obligation_word=word.group(1).lower() if word else "none",  # type: ignore[arg-type]
                ),
                obligation="required",
                safety_class=False,
                must_check=False,
                status="active",
                canonical_unit=None,
                normalized_value=None,
            )


async def extract_claims(
    ctx: RunContext, unit_state: UnitState, document_ids: Sequence[str]
) -> None:
    """What the supplier documents say about each requirement's attribute. The required value is
    never sent, so the answer cannot be anchored on it."""
    run_state: RunState = unit_state.data
    wanted = sorted(run_state.requirements.values(), key=lambda r: r.requirement_id)
    if not wanted:
        return
    items = [{"item": n, "attribute": r.draft.term} for n, r in enumerate(wanted, start=1)]
    for part in _parts(_lines(ctx, unit_state, document_ids)):
        if _out_of_budget(ctx, unit_state, "supplier statements"):
            run_state.unchecked_requirement_ids.update(r.requirement_id for r in wanted)
            return
        answer = await _ask(
            ctx,
            unit_state,
            "find_offers",
            {"items": items, "lines": [{"line": n, "text": ln.text} for n, ln in part]},
            _Offers,
        )
        numbered = dict(part)
        for offer in answer.offers:
            line = numbered.get(offer.line)
            if line is None or not 1 <= offer.item <= len(wanted):
                continue
            req = wanted[offer.item - 1]
            evidence = _cite(ctx, unit_state, line, f"claim:{req.draft.term}"[:200])
            if evidence is None:
                continue
            claim_id = ids.claim_id(evidence.evidence_id, req.requirement_id)
            offered_for = run_state.offered_for.setdefault(req.requirement_id, [])
            if claim_id in offered_for:
                continue
            offered_for.append(claim_id)
            value = _stated(offer.value, line.text)
            record = ctx.docs.document(line.document_id)
            doc_type = _DOC_TYPES.get(record.doc_type, "other")
            rank, tier, admissible, reason = rank_and_tier(
                doc_type, document_id=line.document_id, has_model=False, is_assertion_only=False
            )
            run_state.claims[claim_id] = ClaimRecord(
                claim_id=claim_id,
                draft=ClaimDraft(
                    document_id=line.document_id,
                    evidence_id=evidence.evidence_id,
                    document_type=doc_type,
                    identity=Identity(maker=None, model=None),
                    parameter="unmapped",
                    value=value,
                    unit=None,
                ),
                evidence_rank=rank,
                evidence_tier=tier,
                admissible=admissible,
                inadmissible_reason=reason,
                extraction_route="text",
                agreement=Decimal("1"),
                normalized_value=None,
                canonical_unit=None,
                unverified=False,
            )


def undetermined_open_item(ctx: RunContext, finding_ids: Sequence[str]) -> OpenItem:
    return OpenItem(
        open_item_id="OI-" + digest26([ctx.run_id, "unmapped_comparison"]),
        reason_code=OpenItemReason.EVIDENCE_INSUFFICIENT,
        needed="Compare each requirement with the supplier wording quoted beside it.",
        from_role=str(ctx.specialist_id),
        question=(
            f"{len(finding_ids)} requirement(s) have no checking rule for this equipment class, "
            "so none was decided. Compare the quoted lines and record any deviation."
        ),
        answer_schema={},
        blocking=False,
        deadline=None,
        finding_ids=list(finding_ids),
        owner_role="submittal_reviewer",
    )
