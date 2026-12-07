"""Fixed-order compliance pipelines and deterministic parity helpers (DOC3 §P.3.5)."""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, cast

from amber.core.agent import CLAIMS, AgentClaim, PipelineSpec, Step, UnitState
from amber.core.contract import EquipmentClass
from amber.core.contract.evidence import Locator
from amber.core.contract.finding import Confidence, Finding
from amber.core.contract.ids import finding_id, subject_key
from amber.core.contract.tasks.compliance import (
    PAYLOAD_BY_TYPE,
    Condition,
    Operator,
    SourceKind,
    subject_family_for,
)
from amber.core.specialist import RunContext
from amber.core.tools import record_evidence
from amber.specialists.compliance import extract
from amber.specialists.compliance.domain import addenda, csi, dictionary, ids, units
from amber.specialists.compliance.models import (
    ClaimDraft,
    ClaimRecord,
    Identity,
    RequirementDraft,
    RequirementRecord,
    RunState,
)
from amber.specialists.compliance.rules.admissibility import rank_and_tier

__all__ = [
    "CODE_PIPELINES",
    "PIPELINES",
    "code_build_finalize",
    "code_claims_finalize",
    "code_reread_finalize",
    "reads_whole_documents",
]

CONFIG_ROOT = Path(__file__).resolve().parents[4] / "config" / "compliance"

_OBLIGATION_RE = re.compile(r"\b(shall|must|minimum|maximum|should|may)\b", re.IGNORECASE)
_NUM_UNIT_RE = re.compile(
    r"(?:(>=|<=|>|<|=|at least|not exceed|minimum|maximum)\s*)?"
    r"(-?\d+(?:\.\d+)?)\s*([A-Za-z%/°][A-Za-z0-9/%°-]*)?",
    re.IGNORECASE,
)
_MAKER_MODEL_RE = re.compile(
    r"(?:maker|manufacturer)\s*:\s*([A-Za-z0-9_.-]+).*?"
    r"(?:model)\s*:\s*([A-Za-z0-9_.-]+)",
    re.IGNORECASE | re.DOTALL,
)


def _load_dict() -> list[dictionary.DictionaryEntry]:
    entries, _ = dictionary.load(CONFIG_ROOT / "dictionary.yaml")
    return entries


_LOAD_PCT_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*%\s*load\b", re.IGNORECASE)
_PF_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*pf\b|\bpower\s+factor\s+(\d+(?:\.\d+)?)\b", re.IGNORECASE)


def _infer_condition(line: str, entry: dictionary.DictionaryEntry) -> Any:
    from amber.core.contract.tasks.compliance import Condition

    keys = {k.removesuffix("?") for k in entry.condition_keys}
    low = line.casefold()
    kwargs: dict[str, Any] = {}
    if "rating_class" in keys:
        if "standby" in low or "emergency standby" in low:
            kwargs["rating_class"] = "ISO_ESP"
        elif "prime" in low:
            kwargs["rating_class"] = "ISO_PRP"
        elif "continuous" in low:
            kwargs["rating_class"] = "ISO_COP"
    if "load_pct" in keys:
        m_load = _LOAD_PCT_RE.search(line)
        if m_load:
            kwargs["load_pct"] = Decimal(m_load.group(1))
    if "power_factor" in keys:
        m_pf = _PF_RE.search(line)
        if m_pf:
            kwargs["power_factor"] = Decimal(m_pf.group(1) or m_pf.group(2))
    return Condition(**kwargs)


def _infer_operator(line: str, raw_op: str | None) -> Operator:
    low = line.casefold()
    if raw_op in (">=", "minimum", "at least") or "at least" in low or "minimum" in low:
        return "ge"
    if raw_op in ("<=", "maximum", "not exceed") or "maximum" in low or "not exceed" in low:
        return "le"
    if raw_op == ">":
        return "gt"
    if raw_op == "<":
        return "lt"
    return "ge"


def _doc_ids_for_build(state: RunState) -> list[str]:
    spec_docs = cast(list[object], state.task.get("spec_document_ids") or [])
    draw_docs = cast(list[object], state.task.get("drawing_document_ids") or [])
    add_docs = cast(list[object], state.task.get("addendum_document_ids") or [])
    return [str(d) for d in [*spec_docs, *draw_docs, *add_docs]]


def _doc_ids_for_claims(
    state: RunState, ctx: RunContext, *, unit_id: str | None = None
) -> list[str]:
    raw_sub = state.task.get("submittal_document_ids")
    raw_cand = state.task.get("candidate_document_ids")
    if isinstance(raw_sub, list) and raw_sub:
        docs = [str(d) for d in cast(list[object], raw_sub)]
    elif isinstance(raw_cand, list) and raw_cand:
        docs = [str(d) for d in cast(list[object], raw_cand)]
    else:
        docs = [str(d) for d in ctx.request.document_ids]
    if unit_id and unit_id in docs:
        docs = [unit_id]
    return [d for d in docs if ctx.docs.document(d).scope_id in ctx.scope_ids]


def _extract_reqs_from_text(
    doc_id: str,
    page_no: int,
    text: str,
    *,
    eq_class: EquipmentClass,
    entries: list[dictionary.DictionaryEntry],
    ctx: RunContext,
    unit_state: UnitState,
    run_state: RunState,
) -> None:
    nodes = csi.outline([{"page": page_no, "text": text}])
    section = str((run_state.task.get("spec_sections") or ["26 32 15"])[0])
    article = "2.1"
    for node in nodes:
        if node.kind == "article":
            article = node.heading.split()[0]
            break

    source_kind: SourceKind = (
        "addendum"
        if doc_id in (run_state.task.get("addendum_document_ids") or [])
        else "drawing_schedule"
        if doc_id in (run_state.task.get("drawing_document_ids") or [])
        else "spec_part2"
    )

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        matched_entry: dictionary.DictionaryEntry | None = None
        matched_term = ""
        low = line.casefold()
        for entry in entries:
            if entry.equipment_classes != "all" and eq_class not in entry.equipment_classes:
                continue
            for syn in entry.synonyms:
                if syn.casefold() in low:
                    matched_entry = entry
                    matched_term = syn
                    break
            if matched_entry is not None:
                break
        if matched_entry is None:
            continue

        num_match = _NUM_UNIT_RE.search(line[low.find(matched_term.casefold()) :])
        if num_match is None:
            continue
        raw_op, raw_num, raw_unit = num_match.group(1), num_match.group(2), num_match.group(3)
        ob_match = _OBLIGATION_RE.search(line)
        raw_ob = ob_match.group(1).lower() if ob_match else "shall"
        ob_word: Literal["shall", "must", "minimum", "maximum", "should", "may", "none"] = (
            raw_ob  # type: ignore[assignment]
            if raw_ob in ("shall", "must", "minimum", "maximum", "should", "may")
            else "shall"
        )
        pos = text.find(line)
        locator = (
            Locator(page=page_no, bbox=None, char_span=(pos, pos + len(line)))
            if pos >= 0
            else Locator(page=page_no, bbox=None)
        )
        ev = ctx.docs.cite(
            doc_id,
            locator,
            line,
            claim_supported=f"requirement:{matched_entry.parameter}",
        )
        record_evidence(ev)
        unit_state.evidence[ev.evidence_id] = ev

        unit_str = raw_unit or matched_entry.canonical_unit
        canon_unit = matched_entry.canonical_unit or unit_str
        norm_val: Decimal | None = None
        if canon_unit and unit_str:
            try:
                norm_val = units.normalize(
                    Decimal(raw_num), unit_str, canon_unit, matched_entry.quantity_kind
                )
            except (units.QuantityKindMismatch, ValueError):
                norm_val = None

        ordinal = 1 + sum(
            1
            for req in run_state.requirements.values()
            if req.draft.section == section and req.draft.article == article
        )
        req_id = ids.requirement_id(section, article, matched_entry.param_code, ordinal)
        draft = RequirementDraft(
            source_kind=source_kind,
            section=section,
            article=article,
            span_evidence_id=ev.evidence_id,
            term=matched_term,
            parameter=matched_entry.parameter,
            operator=_infer_operator(line, raw_op),
            value=Decimal(raw_num),
            unit=unit_str,
            condition=_infer_condition(line, matched_entry),
            obligation_word=ob_word,
        )
        req = RequirementRecord(
            requirement_id=req_id,
            requirement_set_id=run_state.requirement_set_id or "RS-PENDING",
            draft=draft,
            obligation=(
                "required"
                if ob_word in ("shall", "must", "minimum", "maximum")
                else "preferred"
                if ob_word == "should"
                else "informational"
            ),
            safety_class=matched_entry.safety_class,
            must_check=matched_entry.parameter in set(run_state.must_check_parameters),
            status="active",
            canonical_unit=canon_unit,
            normalized_value=norm_val,
        )
        run_state.requirements[req_id] = req


def _extract_claims_from_text(
    doc_id: str,
    page_no: int,
    text: str,
    *,
    eq_class: EquipmentClass,
    entries: list[dictionary.DictionaryEntry],
    ctx: RunContext,
    unit_state: UnitState,
    run_state: RunState,
) -> None:
    id_match = _MAKER_MODEL_RE.search(text)
    identity = Identity(
        maker=id_match.group(1) if id_match else None,
        model=id_match.group(2) if id_match else None,
    )
    doc_type = run_state.doc_types.get(doc_id, "SD-03")
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        low = line.casefold()
        matched_entry: dictionary.DictionaryEntry | None = None
        matched_term = ""
        for entry in entries:
            if entry.equipment_classes != "all" and eq_class not in entry.equipment_classes:
                continue
            for syn in entry.synonyms:
                if syn.casefold() in low:
                    matched_entry = entry
                    matched_term = syn
                    break
            if matched_entry is not None:
                break
        if matched_entry is None:
            continue

        num_match = _NUM_UNIT_RE.search(line[low.find(matched_term.casefold()) :])
        if num_match is None:
            continue
        raw_num, raw_unit = num_match.group(2), num_match.group(3)
        cpos = text.find(line)
        clocator = (
            Locator(page=page_no, bbox=None, char_span=(cpos, cpos + len(line)))
            if cpos >= 0
            else Locator(page=page_no, bbox=None)
        )
        ev = ctx.docs.cite(
            doc_id,
            clocator,
            line,
            claim_supported=f"claim:{matched_entry.parameter}",
        )
        record_evidence(ev)
        unit_state.evidence[ev.evidence_id] = ev

        unit_str = raw_unit or matched_entry.canonical_unit
        canon_unit = matched_entry.canonical_unit or unit_str
        norm_val: Decimal | None = None
        unverified = False
        if canon_unit and unit_str:
            try:
                norm_val = units.normalize(
                    Decimal(raw_num), unit_str, canon_unit, matched_entry.quantity_kind
                )
            except (units.QuantityKindMismatch, ValueError):
                unverified = True

        rank, tier, admissible, reason = rank_and_tier(
            doc_type,  # type: ignore[arg-type]
            document_id=doc_id,
            has_model=bool(identity.model),
            is_assertion_only=False,
        )
        cid = ids.claim_id(ev.evidence_id, matched_entry.parameter)
        draft = ClaimDraft(
            document_id=doc_id,
            evidence_id=ev.evidence_id,
            document_type=doc_type,  # type: ignore[arg-type]
            identity=identity,
            parameter=matched_entry.parameter,
            value=Decimal(raw_num),
            unit=unit_str,
            condition=_infer_condition(line, matched_entry),
            qualifier="firm",
        )
        rec = ClaimRecord(
            claim_id=cid,
            draft=draft,
            evidence_rank=rank,
            evidence_tier=tier,
            admissible=admissible,
            inadmissible_reason=reason,
            extraction_route="text",
            agreement=Decimal("1"),
            normalized_value=norm_val,
            canonical_unit=canon_unit,
            unverified=unverified,
        )
        run_state.claims[cid] = rec


def _reconcile_agent_claims(
    agent_claims: list[AgentClaim],
    unit_state: UnitState,
    run_state: RunState,
    *,
    entries: list[dictionary.DictionaryEntry],
    mode: Literal["build", "claims"],
) -> None:
    if not agent_claims:
        return
    entries_by_param = {e.parameter: e for e in entries}
    for ac in agent_claims:
        if not ac.evidence_ids:
            continue
        ev_id = ac.evidence_ids[0]
        ev = unit_state.evidence.get(ev_id)
        if ev is None:
            continue
        param = ac.field or "unmapped"
        entry = entries_by_param.get(param)
        raw_val = (ac.value or ev.quote or "").strip()
        num_match = _NUM_UNIT_RE.search(raw_val)
        parsed_val: Decimal | str = Decimal(num_match.group(2)) if num_match else raw_val
        unit_str = (
            ac.unit
            or (num_match.group(3) if num_match else None)
            or (entry.canonical_unit if entry else None)
        )
        canon_unit = entry.canonical_unit if entry else unit_str
        if mode == "build":
            if any(r.draft.span_evidence_id == ev_id for r in run_state.requirements.values()):
                continue
            section = str((run_state.task.get("spec_sections") or ["26 32 15"])[0])
            article = "2.1"
            param_code = entry.param_code if entry else "UNM"
            ordinal = 1 + len(run_state.requirements)
            req_id = ids.requirement_id(section, article, param_code, ordinal)
            norm_val: Decimal | None = None
            if isinstance(parsed_val, Decimal) and canon_unit and unit_str:
                try:
                    qk = entry.quantity_kind if entry else units.quantity_kind(canon_unit)
                    norm_val = units.normalize(parsed_val, unit_str, canon_unit, qk)
                except (units.QuantityKindMismatch, ValueError):
                    norm_val = None
            source_kind_ac: SourceKind = (
                "addendum"
                if ev.document_id in (run_state.task.get("addendum_document_ids") or [])
                else "spec_part2"
            )
            run_state.requirements[req_id] = RequirementRecord(
                requirement_id=req_id,
                requirement_set_id=run_state.requirement_set_id or "RS-PENDING",
                draft=RequirementDraft(
                    source_kind=source_kind_ac,
                    section=section,
                    article=article,
                    span_evidence_id=ev_id,
                    term=param,
                    parameter=param,
                    operator=_infer_operator(ev.quote or raw_val, None),
                    value=parsed_val,
                    unit=unit_str,
                    condition=_infer_condition(ev.quote, entry)
                    if entry is not None
                    else Condition(),
                    obligation_word="shall",
                ),
                obligation="required",
                safety_class=entry.safety_class if entry else False,
                must_check=param in set(run_state.must_check_parameters),
                status="active",
                canonical_unit=canon_unit,
                normalized_value=norm_val,
            )
        else:
            cid = ids.claim_id(ev_id, param)
            if cid in run_state.claims:
                continue
            id_match = _MAKER_MODEL_RE.search(ev.quote)
            identity = Identity(
                maker=id_match.group(1) if id_match else None,
                model=id_match.group(2) if id_match else None,
            )
            norm_val_c: Decimal | None = None
            unverified = False
            if isinstance(parsed_val, Decimal) and canon_unit and unit_str:
                try:
                    qk = entry.quantity_kind if entry else units.quantity_kind(canon_unit)
                    norm_val_c = units.normalize(parsed_val, unit_str, canon_unit, qk)
                except (units.QuantityKindMismatch, ValueError):
                    unverified = True
            doc_id_str = str(ev.document_id or "")
            rank, tier, admissible, reason = rank_and_tier(
                "SD-03",
                document_id=doc_id_str,
                has_model=bool(identity.model),
                is_assertion_only=False,
            )
            run_state.claims[cid] = ClaimRecord(
                claim_id=cid,
                draft=ClaimDraft(
                    document_id=doc_id_str,
                    evidence_id=ev_id,
                    document_type="SD-03",
                    identity=identity,
                    parameter=param,
                    value=parsed_val,
                    unit=unit_str,
                    condition=_infer_condition(ev.quote, entry)
                    if entry is not None
                    else Condition(),
                    qualifier="firm",
                ),
                evidence_rank=rank,
                evidence_tier=tier,
                admissible=admissible,
                inadmissible_reason=reason,
                extraction_route="text",
                agreement=Decimal("1"),
                normalized_value=norm_val_c,
                canonical_unit=canon_unit,
                unverified=unverified,
            )


def _req_finding(req: RequirementRecord, run_state: RunState) -> Finding:
    payload_dict: dict[str, Any] = {
        "requirement_id": req.requirement_id,
        "requirement_set_id": req.requirement_set_id,
        "source_kind": req.draft.source_kind,
        "section": req.draft.section,
        "article": req.draft.article,
        "parameter": req.draft.parameter,
        "operator": req.draft.operator,
        "value": req.draft.value,
        "unit": req.draft.unit,
        "condition": req.draft.condition.model_dump(mode="json"),
        "obligation": req.obligation,
        "applies_to": list(req.draft.applies_to),
        "safety_class": req.safety_class,
        "must_check": req.must_check,
        "edition": req.draft.edition_printed,
        "status": req.status,
        "split_from": req.draft.parent_evidence_id,
        "addendum_ref": req.addendum_ref,
        "precedence_rule": req.precedence_rule or run_state.precedence_rule,
    }
    model = PAYLOAD_BY_TYPE["requirement_record"].model_validate(payload_dict)
    pj = model.model_dump(mode="json")
    family = subject_family_for("requirement_record", pj)
    sids = {"requirement_id": req.requirement_id}
    ev_ids = [req.draft.span_evidence_id]
    values = model.to_values({"value": ev_ids})
    return Finding(
        finding_id=finding_id("requirement_record", sids, ev_ids),
        subject_key=subject_key(family, sids),
        type="requirement_record",
        statement=f"Extracted requirement for {req.draft.parameter}.",
        severity="info",
        values=values,
        confidence=Confidence(
            band="low",
            value=None,
            kind="extraction",
            calibration="uncalibrated",
            method="compliance code assembly",
            interval=None,
        ),
        evidence_ids=ev_ids,
        payload=pj,
    )


def code_build_finalize(ctx: RunContext, unit_state: UnitState) -> list[str]:
    """Build-phase finalizer: extract (pipeline) or reconcile (agentic) requirements."""
    run_state: RunState = unit_state.data
    entries = _load_dict()
    eq_class: EquipmentClass = run_state.equipment_class or "generator_diesel"
    if ctx.mode == "pipeline" and not run_state.requirements:
        for doc_id in _doc_ids_for_build(run_state):
            if ctx.docs.document(doc_id).scope_id not in ctx.scope_ids:
                continue
            for page_no in range(1, ctx.docs.page_count(doc_id) + 1):
                page = ctx.docs.page(doc_id, page_no)
                _extract_reqs_from_text(
                    doc_id,
                    page_no,
                    page.text,
                    eq_class=eq_class,
                    entries=entries,
                    ctx=ctx,
                    unit_state=unit_state,
                    run_state=run_state,
                )
    elif ctx.mode == "agentic":
        agent_claims: list[AgentClaim] = list(unit_state.observations.get(CLAIMS, []))
        _reconcile_agent_claims(agent_claims, unit_state, run_state, entries=entries, mode="build")

    if run_state.addenda_ops:
        ordered, _diffs = addenda.apply(run_state.requirements, run_state.addenda_ops)
        run_state.requirements.clear()
        run_state.requirements.update(ordered)

    rset_id = run_state.requirement_set_id
    if not rset_id or rset_id == "RS-PENDING":
        doc_hashes = [
            run_state.source_doc_hashes.get(doc_id, doc_id)
            for doc_id in sorted(_doc_ids_for_build(run_state))
        ] or [run_state.task.get("requirement_set_id") or "empty"]
        rset_id = ids.requirement_set_id(
            doc_hashes,
            run_state.task,
            run_state.precedence_hash or "unset",
            run_state.dictionary_version or "dict-v1",
            run_state.rule_pack_version or "rp-v1",
        )
        run_state.requirement_set_id = rset_id

    for rid, req in list(run_state.requirements.items()):
        if req.requirement_set_id != rset_id:
            run_state.requirements[rid] = req.model_copy(update={"requirement_set_id": rset_id})

    if run_state.tool == "compliance.build_requirement_set":
        existing_ids = {f.finding_id for f in unit_state.findings}
        for req in sorted(run_state.requirements.values(), key=lambda r: r.requirement_id):
            f = _req_finding(req, run_state)
            if f.finding_id not in existing_ids and f.evidence_ids[0] in unit_state.evidence:
                unit_state.findings.append(f)
                existing_ids.add(f.finding_id)
    return sorted(run_state.requirements)


def code_claims_finalize(ctx: RunContext, unit_state: UnitState) -> list[str]:
    """Claims-phase deterministic finalizer: extract (pipeline) or reconcile (agentic) claims."""
    run_state: RunState = unit_state.data
    entries = _load_dict()
    eq_class: EquipmentClass = run_state.equipment_class or "generator_diesel"
    if ctx.mode == "pipeline":
        for doc_id in _doc_ids_for_claims(run_state, ctx, unit_id=unit_state.unit_id):
            for page_no in range(1, ctx.docs.page_count(doc_id) + 1):
                page = ctx.docs.page(doc_id, page_no)
                _extract_claims_from_text(
                    doc_id,
                    page_no,
                    page.text,
                    eq_class=eq_class,
                    entries=entries,
                    ctx=ctx,
                    unit_state=unit_state,
                    run_state=run_state,
                )
    elif ctx.mode == "agentic":
        agent_claims: list[AgentClaim] = list(unit_state.observations.get(CLAIMS, []))
        _reconcile_agent_claims(agent_claims, unit_state, run_state, entries=entries, mode="claims")

    # Also ensure cited requirement evidence from build phase / pre_core is carried cleanly
    return sorted(run_state.claims)


def code_reread_finalize(ctx: RunContext, unit_state: UnitState) -> list[str]:
    """Reread-phase deterministic finalizer: reconcile additional claims discovered on reread."""
    run_state: RunState = unit_state.data
    if ctx.mode == "agentic":
        agent_claims: list[AgentClaim] = list(unit_state.observations.get(CLAIMS, []))
        _reconcile_agent_claims(
            agent_claims, unit_state, run_state, entries=_load_dict(), mode="claims"
        )
    return sorted(run_state.claims)


def reads_whole_documents(ctx: RunContext, run_state: RunState) -> bool:
    """A class the dictionary does not cover, or a profile that asks for it (`read_documents`):
    `extract.py` reads the documents, one question a step, with no open tool loop."""
    return ctx.mode == "agentic" and (
        bool(ctx.profile.flags.get("read_documents"))
        or not extract.dictionary_covers(
            run_state.equipment_class or "generator_diesel", _load_dict()
        )
    )


async def _build_step(ctx: RunContext, unit_state: UnitState) -> list[str]:
    run_state: RunState = unit_state.data
    if reads_whole_documents(ctx, run_state) and not run_state.requirements:
        await extract.extract_requirements(ctx, unit_state, _doc_ids_for_build(run_state))
    return code_build_finalize(ctx, unit_state)


async def _claims_step(ctx: RunContext, unit_state: UnitState) -> list[str]:
    run_state: RunState = unit_state.data
    if reads_whole_documents(ctx, run_state):
        await extract.extract_claims(
            ctx, unit_state, _doc_ids_for_claims(run_state, ctx, unit_id=unit_state.unit_id)
        )
    return code_claims_finalize(ctx, unit_state)


def _first_spec_doc(unit_state: UnitState) -> dict[str, Any]:
    docs = cast(list[object], unit_state.data.task.get("spec_document_ids") or [])
    return {"document_id": str(docs[0])} if docs else {}


def _first_claim_doc(unit_state: UnitState) -> dict[str, Any]:
    task = unit_state.data.task
    docs = cast(
        list[object],
        task.get("submittal_document_ids") or task.get("candidate_document_ids") or [],
    )
    return {"document_id": str(docs[0]), "page": 1} if docs else {"page": 1}


PIPELINES: dict[str, PipelineSpec] = {
    "compliance.build_requirement_set": PipelineSpec(
        phases={
            "build": (
                Step("list_documents", "list_documents"),
                Step("outline_spec", "outline_spec", args=_first_spec_doc),
                Step("get_references", "get_references", args=_first_spec_doc),
                Step("finalize_build", _build_step),
            )
        }
    ),
    "compliance.check_submittal": PipelineSpec(
        phases={
            "build": (
                Step("list_documents", "list_documents"),
                Step("outline_spec", "outline_spec", args=_first_spec_doc),
                Step("finalize_build", _build_step),
            ),
            "claims": (
                Step("list_documents", "list_documents"),
                Step("read_page", "read_page", args=_first_claim_doc),
                Step("finalize_claims", _claims_step),
            ),
            "reread": (Step("finalize_reread", code_reread_finalize),),
        }
    ),
    "compliance.check_candidate": PipelineSpec(
        phases={
            "build": (
                Step("list_documents", "list_documents"),
                Step("outline_spec", "outline_spec", args=_first_spec_doc),
                Step("finalize_build", _build_step),
            ),
            "claims": (
                Step("list_documents", "list_documents"),
                Step("read_page", "read_page", args=_first_claim_doc),
                Step("finalize_claims", _claims_step),
            ),
            "reread": (Step("finalize_reread", code_reread_finalize),),
        }
    ),
}

CODE_PIPELINES: dict[str, PipelineSpec] = {
    tool: PipelineSpec(
        phases={
            phase: tuple(step for step in steps if not isinstance(step.target, str))
            for phase, steps in spec.phases.items()
        }
    )
    for tool, spec in PIPELINES.items()
}
"""The code steps alone: the run of a class with no dictionary parameter (`extract.py`)."""
