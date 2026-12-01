"""Agent-visible compliance specialist tools and phase-aware ToolSet builder (DOC3 §P.3.3)."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast

from pydantic import Field

from amber.core.contract import EquipmentClass, OpenModel, StrictModel
from amber.core.contract.tasks.compliance import Condition, ExtractionRoute, Verdict
from amber.core.ingest import stitch_tables
from amber.core.tools import SHARED_TOOL_NAMES, Tool, ToolSet, run_evidence, shared_toolset
from amber.specialists.compliance.domain import allowlist, csi, dictionary, ids, units
from amber.specialists.compliance.models import (
    AddendumOp,
    ClaimDraft,
    ClaimRecord,
    DeclarationDraft,
    RequirementDraft,
    RequirementRecord,
    RunState,
    from_local_value,
)
from amber.specialists.compliance.rules.admissibility import rank_and_tier
from amber.specialists.compliance.rules.verdict import compute_pair

if TYPE_CHECKING:
    from amber.core.specialist import RunContext

__all__ = [
    "ApplyAddendumOpArgs",
    "ApplyAddendumOpResult",
    "CompareArgs",
    "CompareResult",
    "GetReferencesArgs",
    "GetReferencesResult",
    "GetScheduleArgs",
    "GetScheduleResult",
    "LocatedError",
    "LookupDictionaryArgs",
    "LookupDictionaryResult",
    "LookupStandardArgs",
    "LookupStandardResult",
    "OutlineSpecArgs",
    "OutlineSpecResult",
    "RecordClaimArgs",
    "RecordClaimResult",
    "RecordDeclarationArgs",
    "RecordDeclarationResult",
    "RecordRequirementArgs",
    "RecordRequirementResult",
    "build_toolset",
]

CONFIG_ROOT = Path(__file__).resolve().parents[4] / "config" / "compliance"


# --- shared repair & arg/result models ---------------------------------------------------------


class LocatedError(OpenModel):
    field: str
    error: str
    quote: str | None = None


class OutlineSpecArgs(StrictModel):
    document_id: str


class OutlineNodeOut(OpenModel):
    kind: str
    heading: str
    page: int


class OutlineSpecResult(OpenModel):
    document_id: str
    nodes: list[OutlineNodeOut]


class GetReferencesArgs(StrictModel):
    document_id: str


class RefStdOut(OpenModel):
    org: str
    designation: str
    edition_printed: str | None = None
    title: str | None = None


class GetReferencesResult(OpenModel):
    document_id: str
    references: list[RefStdOut]


class GetScheduleArgs(StrictModel):
    document_id: str
    page: int = Field(ge=1)


class ScheduleRowOut(OpenModel):
    cells: list[str]
    page: int


class GetScheduleResult(OpenModel):
    document_id: str
    table_id: str | None
    header: list[str]
    rows: list[ScheduleRowOut]
    sc16_ok: bool


class LookupDictionaryArgs(StrictModel):
    term: str
    equipment_class: EquipmentClass


class DictionaryEntryOut(OpenModel):
    parameter: str
    param_code: str
    quantity_kind: str
    canonical_unit: str | None
    better_direction: Literal["higher", "lower", "none"]
    condition_keys: list[str]
    safety_class: bool


class LookupDictionaryResult(OpenModel):
    entries: list[DictionaryEntryOut]


class LookupStandardArgs(StrictModel):
    designation: str


class LookupStandardResult(OpenModel):
    designation: str
    title: str | None = None
    on_allowlist: bool
    edition_printed: str | None = None


class RecordRequirementArgs(StrictModel):
    draft: dict[str, Any]


class RecordRequirementResult(OpenModel):
    requirement_id: str | None = None
    located_error: LocatedError | None = None


class RecordClaimArgs(StrictModel):
    draft: dict[str, Any]


class RecordClaimResult(OpenModel):
    claim_id: str | None = None
    evidence_rank: int | None = None
    evidence_tier: str | None = None
    located_error: LocatedError | None = None


class RecordDeclarationArgs(StrictModel):
    draft: dict[str, Any]


class RecordDeclarationResult(OpenModel):
    declaration_id: str | None = None
    located_error: LocatedError | None = None


class ApplyAddendumOpArgs(StrictModel):
    op: dict[str, Any]


class ApplyAddendumOpResult(OpenModel):
    op: str
    requirement_id: str | None = None
    queued_count: int


class CompareArgs(StrictModel):
    requirement_id: str
    claim_id: str


class CompareResult(OpenModel):
    requirement_id: str
    claim_id: str
    verdict_candidate: Verdict
    margin: Decimal | None = None
    reason: str


# --- helper loaders ----------------------------------------------------------------------------


def _dictionary_entries() -> list[dictionary.DictionaryEntry]:
    entries, _ = dictionary.load(CONFIG_ROOT / "dictionary.yaml")
    return entries


def _allowlist_entries() -> list[allowlist.StandardEntry]:
    return allowlist.load(CONFIG_ROOT / "standards_allowlist.yaml").entries


def _coerce_local_draft_value(payload: dict[str, Any]) -> dict[str, Any]:
    out = dict(payload)
    val = out.get("value")
    if isinstance(val, Mapping) and "value_kind" in val:
        out["value"] = from_local_value(cast(Mapping[str, Any], val))
    cond = out.get("condition")
    if cond is None:
        out["condition"] = Condition()
    return out


def _normalize_numeric(
    value: Any,
    unit: str | None,
    canonical_unit: str | None,
    qty_kind: str | None = None,
) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float, Decimal)):
        if canonical_unit and unit:
            qk = qty_kind or units.quantity_kind(canonical_unit)
            return units.normalize(Decimal(str(value)), unit, canonical_unit, qk)
        return Decimal(str(value))
    return None


# --- Tool implementations (all read_only=True; write only to in-memory RunState) ----------------


class OutlineSpecTool(Tool[OutlineSpecArgs, OutlineSpecResult]):
    name = "outline_spec"
    description = "Parse Part 1/2/3 headings and article spans in a spec document."
    args_model = OutlineSpecArgs
    result_model = OutlineSpecResult

    async def run(self, args: OutlineSpecArgs, ctx: RunContext) -> OutlineSpecResult:
        self.check_document(ctx, args.document_id)
        n_pages = ctx.docs.page_count(args.document_id)
        pages = [
            {"page": p, "text": ctx.docs.page(args.document_id, p).text}
            for p in range(1, n_pages + 1)
        ]
        nodes = [
            OutlineNodeOut(kind=node.kind, heading=node.heading, page=node.page)
            for node in csi.outline(pages)
        ]
        return OutlineSpecResult(document_id=args.document_id, nodes=nodes)


class GetReferencesTool(Tool[GetReferencesArgs, GetReferencesResult]):
    name = "get_references"
    description = "Extract referenced standards (org, designation, edition) from a spec document."
    args_model = GetReferencesArgs
    result_model = GetReferencesResult

    async def run(self, args: GetReferencesArgs, ctx: RunContext) -> GetReferencesResult:
        self.check_document(ctx, args.document_id)
        n_pages = ctx.docs.page_count(args.document_id)
        refs: list[RefStdOut] = []
        for p in range(1, n_pages + 1):
            for ref in csi.parse_references(ctx.docs.page(args.document_id, p).text):
                refs.append(
                    RefStdOut(
                        org=ref.org,
                        designation=ref.designation,
                        edition_printed=ref.edition_printed,
                        title=ref.title,
                    )
                )
        return GetReferencesResult(document_id=args.document_id, references=refs)


class GetScheduleTool(Tool[GetScheduleArgs, GetScheduleResult]):
    name = "get_schedule"
    description = "Read and stitch a drawing/equipment schedule starting at `page`."
    args_model = GetScheduleArgs
    result_model = GetScheduleResult

    async def run(self, args: GetScheduleArgs, ctx: RunContext) -> GetScheduleResult:
        self.check_document(ctx, args.document_id)
        raw_tables = [t for t in ctx.docs.tables(args.document_id) if t.page_no >= args.page]
        stitched = stitch_tables(raw_tables, x_tolerance=12.0)
        for tbl in stitched:
            if tbl.page_no == args.page or tbl.page_no >= args.page:
                header = [c.text for c in tbl.header]
                rows = [
                    ScheduleRowOut(cells=[c.text for c in r], page=tbl.page_no) for r in tbl.rows
                ]
                sc16_ok = bool(header) and all(len(r.cells) == len(header) for r in rows)
                return GetScheduleResult(
                    document_id=args.document_id,
                    table_id=tbl.table_id,
                    header=header,
                    rows=rows,
                    sc16_ok=sc16_ok,
                )
        return GetScheduleResult(
            document_id=args.document_id,
            table_id=None,
            header=[],
            rows=[],
            sc16_ok=False,
        )


class LookupDictionaryTool(Tool[LookupDictionaryArgs, LookupDictionaryResult]):
    name = "lookup_dictionary"
    description = "Look up closed-dictionary parameter entries by synonym and equipment class."
    args_model = LookupDictionaryArgs
    result_model = LookupDictionaryResult

    def __init__(self, entries: list[dictionary.DictionaryEntry] | None = None) -> None:
        self._entries = entries if entries is not None else _dictionary_entries()

    async def run(self, args: LookupDictionaryArgs, ctx: RunContext) -> LookupDictionaryResult:
        del ctx
        matches = dictionary.lookup(args.term, args.equipment_class, self._entries)
        return LookupDictionaryResult(
            entries=[
                DictionaryEntryOut(
                    parameter=e.parameter,
                    param_code=e.param_code,
                    quantity_kind=e.quantity_kind,
                    canonical_unit=e.canonical_unit,
                    better_direction=e.better_direction,
                    condition_keys=list(e.condition_keys),
                    safety_class=e.safety_class,
                )
                for e in matches
            ]
        )


class LookupStandardTool(Tool[LookupStandardArgs, LookupStandardResult]):
    name = "lookup_standard"
    description = "Check whether a standard designation is on the allowlist."
    args_model = LookupStandardArgs
    result_model = LookupStandardResult

    def __init__(self, entries: list[allowlist.StandardEntry] | None = None) -> None:
        self._entries = entries if entries is not None else _allowlist_entries()

    async def run(self, args: LookupStandardArgs, ctx: RunContext) -> LookupStandardResult:
        del ctx
        hit = allowlist.standard(args.designation, self._entries)
        if hit is None:
            return LookupStandardResult(designation=args.designation, on_allowlist=False)
        return LookupStandardResult(
            designation=hit.designation,
            title=f"{hit.organization} {hit.designation}",
            on_allowlist=True,
            edition_printed=hit.editions[-1] if hit.editions else None,
        )


class RecordRequirementTool(Tool[RecordRequirementArgs, RecordRequirementResult]):
    name = "record_requirement"
    description = "Validate a typed RequirementDraft against pass-1 evidence and queue in RunState."
    args_model = RecordRequirementArgs
    result_model = RecordRequirementResult

    def __init__(
        self,
        state: RunState,
        entries: list[dictionary.DictionaryEntry] | None = None,
    ) -> None:
        self._state = state
        self._entries = entries if entries is not None else _dictionary_entries()

    async def run(self, args: RecordRequirementArgs, ctx: RunContext) -> RecordRequirementResult:
        del ctx
        try:
            draft = RequirementDraft.model_validate(_coerce_local_draft_value(args.draft))
        except Exception as exc:
            return RecordRequirementResult(
                located_error=LocatedError(field="draft", error=str(exc))
            )

        try:
            ev = run_evidence(draft.span_evidence_id)
        except KeyError:
            return RecordRequirementResult(
                located_error=LocatedError(
                    field="span_evidence_id",
                    error=f"evidence {draft.span_evidence_id!r} was not cited in pass 1",
                )
            )

        eq_class: EquipmentClass = self._state.equipment_class or "generator_diesel"
        matches = [e for e in self._entries if e.parameter == draft.parameter]
        if not matches:
            matches = dictionary.lookup(draft.term, eq_class, self._entries)
        if not matches and draft.parameter != "unmapped":
            return RecordRequirementResult(
                located_error=LocatedError(
                    field="parameter",
                    error=f"parameter {draft.parameter!r} is not in compliance dictionary",
                    quote=ev.quote,
                )
            )

        dict_entry = matches[0] if matches else None
        canonical_unit = dict_entry.canonical_unit if dict_entry else draft.unit
        try:
            norm_val = _normalize_numeric(
                draft.value,
                draft.unit,
                canonical_unit,
                dict_entry.quantity_kind if dict_entry else None,
            )
        except (units.QuantityKindMismatch, ValueError) as exc:
            return RecordRequirementResult(
                located_error=LocatedError(field="unit", error=str(exc), quote=ev.quote)
            )

        param_code = dict_entry.param_code if dict_entry else "UNM"
        ordinal = 1 + sum(
            1
            for req in self._state.requirements.values()
            if req.draft.section == draft.section and req.draft.article == draft.article
        )
        req_id = ids.requirement_id(draft.section, draft.article, param_code, ordinal)
        obligation = (
            "required"
            if draft.obligation_word in ("shall", "must", "minimum", "maximum")
            else "preferred"
            if draft.obligation_word == "should"
            else "informational"
        )
        must_check = draft.parameter in set(self._state.must_check_parameters)
        record = RequirementRecord(
            requirement_id=req_id,
            requirement_set_id=self._state.requirement_set_id or "RS-PENDING",
            draft=draft,
            obligation=obligation,
            safety_class=dict_entry.safety_class if dict_entry else False,
            must_check=must_check,
            status="active",
            canonical_unit=canonical_unit,
            normalized_value=norm_val,
        )
        self._state.requirements[req_id] = record
        self._state.reads.setdefault("documents", [])
        doc_id = str(ev.document_id or "")
        if doc_id and doc_id not in self._state.reads["documents"]:
            self._state.reads["documents"].append(doc_id)
        return RecordRequirementResult(requirement_id=req_id)


class RecordClaimTool(Tool[RecordClaimArgs, RecordClaimResult]):
    name = "record_claim"
    description = "Validate a ClaimDraft against pass-1 evidence and record it in RunState."
    args_model = RecordClaimArgs
    result_model = RecordClaimResult

    def __init__(
        self,
        state: RunState,
        entries: list[dictionary.DictionaryEntry] | None = None,
    ) -> None:
        self._state = state
        self._entries = entries if entries is not None else _dictionary_entries()

    async def run(self, args: RecordClaimArgs, ctx: RunContext) -> RecordClaimResult:
        try:
            draft = ClaimDraft.model_validate(_coerce_local_draft_value(args.draft))
        except Exception as exc:
            return RecordClaimResult(located_error=LocatedError(field="draft", error=str(exc)))

        self.check_document(ctx, draft.document_id)
        try:
            ev = run_evidence(draft.evidence_id)
        except KeyError:
            return RecordClaimResult(
                located_error=LocatedError(
                    field="evidence_id",
                    error=f"evidence {draft.evidence_id!r} was not cited in pass 1",
                )
            )

        rank, tier, admissible, reason = rank_and_tier(
            draft.document_type,
            document_id=draft.document_id,
            has_model=bool(draft.identity.model),
            is_assertion_only=draft.is_assertion_only,
        )
        matches = [e for e in self._entries if e.parameter == draft.parameter]
        canonical_unit = matches[0].canonical_unit if matches else draft.unit
        norm_val: Decimal | None = None
        unverified = False
        try:
            norm_val = _normalize_numeric(
                draft.value,
                draft.unit,
                canonical_unit,
                matches[0].quantity_kind if matches else None,
            )
        except (units.QuantityKindMismatch, ValueError):
            unverified = True

        cid = ids.claim_id(draft.evidence_id, draft.parameter)
        raw_route = self._state.doc_routes.get(draft.document_id, "text")
        route: ExtractionRoute = (
            raw_route if raw_route in ("text", "ocr", "vlm", "table") else "text"  # type: ignore[assignment]
        )
        record = ClaimRecord(
            claim_id=cid,
            draft=draft,
            evidence_rank=rank,
            evidence_tier=tier,
            admissible=admissible,
            inadmissible_reason=reason,
            extraction_route=route,
            agreement=Decimal("1"),
            normalized_value=norm_val,
            canonical_unit=canonical_unit,
            unverified=unverified,
        )
        self._state.claims[cid] = record
        self._state.reads.setdefault("documents", [])
        doc_id = str(ev.document_id or "")
        if doc_id and doc_id not in self._state.reads["documents"]:
            self._state.reads["documents"].append(doc_id)
        return RecordClaimResult(claim_id=cid, evidence_rank=rank, evidence_tier=tier)


class RecordDeclarationTool(Tool[RecordDeclarationArgs, RecordDeclarationResult]):
    name = "record_declaration"
    description = "Validate a transmittal DeclarationDraft against RunState requirements."
    args_model = RecordDeclarationArgs
    result_model = RecordDeclarationResult

    def __init__(self, state: RunState) -> None:
        self._state = state

    async def run(self, args: RecordDeclarationArgs, ctx: RunContext) -> RecordDeclarationResult:
        try:
            draft = DeclarationDraft.model_validate(args.draft)
        except Exception as exc:
            return RecordDeclarationResult(
                located_error=LocatedError(field="draft", error=str(exc))
            )

        self.check_document(ctx, draft.document_id)
        try:
            run_evidence(draft.evidence_id)
        except KeyError:
            return RecordDeclarationResult(
                located_error=LocatedError(
                    field="evidence_id",
                    error=f"evidence {draft.evidence_id!r} was not cited in pass 1",
                )
            )
        missing = [rid for rid in draft.requirement_ids if rid not in self._state.requirements]
        if missing:
            return RecordDeclarationResult(
                located_error=LocatedError(
                    field="requirement_ids",
                    error=f"unknown requirement ids: {', '.join(missing)}",
                )
            )
        did = ids.declaration_id(draft.evidence_id)
        self._state.declarations[did] = draft
        return RecordDeclarationResult(declaration_id=did)


class ApplyAddendumOpTool(Tool[ApplyAddendumOpArgs, ApplyAddendumOpResult]):
    name = "apply_addendum_op"
    description = "Queue an AddendumOp (modify/delete/add) to apply in issue order."
    args_model = ApplyAddendumOpArgs
    result_model = ApplyAddendumOpResult

    def __init__(self, state: RunState) -> None:
        self._state = state

    async def run(self, args: ApplyAddendumOpArgs, ctx: RunContext) -> ApplyAddendumOpResult:
        raw_op = dict(args.op)
        if isinstance(raw_op.get("new_draft"), Mapping):
            raw_op["new_draft"] = _coerce_local_draft_value(
                dict(cast(Mapping[str, Any], raw_op["new_draft"]))
            )
        op = AddendumOp.model_validate(raw_op)
        self.check_document(ctx, op.addendum_document_id)
        self._state.addenda_ops.append(op)
        return ApplyAddendumOpResult(
            op=op.op,
            requirement_id=op.target_requirement_id,
            queued_count=len(self._state.addenda_ops),
        )


class CompareTool(Tool[CompareArgs, CompareResult]):
    name = "compare"
    description = "Preview candidate compliance verdict for (requirement_id, claim_id)."
    args_model = CompareArgs
    result_model = CompareResult

    def __init__(
        self,
        state: RunState,
        entries: list[dictionary.DictionaryEntry] | None = None,
    ) -> None:
        self._state = state
        self._entries = entries if entries is not None else _dictionary_entries()

    async def run(self, args: CompareArgs, ctx: RunContext) -> CompareResult:
        del ctx
        req = self._state.requirements[args.requirement_id]
        claim = self._state.claims[args.claim_id]
        entries_by_param = {e.parameter: e for e in self._entries}
        tool_short = self._state.tool.split(".")[-1]
        ok = ids.offered_key(tool_short, self._state.task, self._state.item_id, [claim.claim_id])
        verdict = compute_pair(
            req,
            [claim],
            list(self._state.declarations.values()),
            entries_by_param.get(req.draft.parameter),
            {"offered_key": ok},
        )
        if verdict is None:
            return CompareResult(
                requirement_id=args.requirement_id,
                claim_id=args.claim_id,
                verdict_candidate="cannot_assess",
                reason="requirement inactive",
            )
        return CompareResult(
            requirement_id=args.requirement_id,
            claim_id=args.claim_id,
            verdict_candidate=verdict.verdict,
            margin=verdict.comparison.margin if verdict.comparison else None,
            reason=verdict.comparison.reason if verdict.comparison else verdict.verdict,
        )


# --- build_toolset -----------------------------------------------------------------------------


def build_toolset(ctx: RunContext, state: RunState, phase: str) -> ToolSet:
    """Return read-only, scope-locked phase ToolSet for compliance (§P.3.3, §P.3.4)."""
    del ctx
    entries = _dictionary_entries()
    std_entries = _allowlist_entries()
    base = shared_toolset()
    specialist_tools: list[Tool[Any, Any]] = [
        OutlineSpecTool(),
        GetReferencesTool(),
        GetScheduleTool(),
        LookupDictionaryTool(entries),
        LookupStandardTool(std_entries),
        RecordRequirementTool(state, entries),
        RecordClaimTool(state, entries),
        RecordDeclarationTool(state),
        ApplyAddendumOpTool(state),
        CompareTool(state, entries),
    ]
    by_name: dict[str, Tool[Any, Any]] = {name: base[name] for name in SHARED_TOOL_NAMES}
    for t in specialist_tools:
        by_name[t.name] = t

    if phase == "build":
        names = (
            *SHARED_TOOL_NAMES,
            "outline_spec",
            "get_references",
            "get_schedule",
            "lookup_dictionary",
            "lookup_standard",
            "record_requirement",
            "apply_addendum_op",
        )
    elif phase == "claims":
        names = (
            *SHARED_TOOL_NAMES,
            "lookup_dictionary",
            "lookup_standard",
            "record_claim",
            "record_declaration",
            "compare",
        )
    elif phase == "reread":
        names = (
            "search_doc",
            "read_page",
            "get_table",
            "ocr_page",
            "vlm_page",
            "cite",
            "record_claim",
        )
    else:
        names = tuple(by_name)
    return ToolSet.of(*(by_name[name] for name in names))
