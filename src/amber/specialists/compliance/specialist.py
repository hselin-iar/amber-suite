"""ComplianceSpecialist(BaseSpecialist): plan_core phases, hooks, rules, and persistence."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar, Literal, cast

from amber.core.agent import (
    AgentSpec,
    CoreOutcome,
    GateEffect,
    PipelineSpec,
    current_phase,
    register_agent_spec,
)
from amber.core.contract import EquipmentClass, SpecialistId, StrictModel
from amber.core.contract.envelope import CheckRun, DependsOn, Envelope, OpenItem
from amber.core.contract.evidence import Locator
from amber.core.contract.finding import Confidence, Finding
from amber.core.contract.ids import digest26, finding_id, subject_key
from amber.core.contract.registries import OpenItemReason, RoleAlias
from amber.core.contract.tasks.compliance import (
    PAYLOAD_BY_TYPE,
    VERDICT_TO_TYPE,
    BuildRequirementSetTask,
    CheckCandidateTask,
    CheckSubmittalTask,
    Verdict,
    subject_family_for,
)
from amber.core.evidence import EvidenceError
from amber.core.ingest import IngestIssue, load_ingest_config, scan_issues
from amber.core.specialist import (
    BaseSpecialist,
    CorePlan,
    CoreUnit,
    Phase,
    RunContext,
    ToolEntry,
    register_specialist,
)
from amber.core.store import (
    DecisionRepo,
    FindingRepo,
    ParentRef,
    Ref,
    ScopeGuard,
    Staleness,
    output_hash,
)
from amber.core.tools import ToolSet
from amber.specialists.compliance import extract
from amber.specialists.compliance.assemble import SEVERITY
from amber.specialists.compliance.domain import config, dictionary, ids, linter
from amber.specialists.compliance.models import (
    CandidateScopeMismatch,
    ClaimRecord,
    RequirementRecord,
    RequirementSetNotFound,
    RuleContext,
    RunState,
)
from amber.specialists.compliance.models import (
    CheckRun as ModelCheckRun,
)
from amber.specialists.compliance.pipeline import (
    CODE_PIPELINES,
    PIPELINES,
    reads_whole_documents,
)
from amber.specialists.compliance.prompts import COMPLIANCE_PROMPTS
from amber.specialists.compliance.rules import handoffs as compliance_handoffs
from amber.specialists.compliance.rules.admissibility import apply_identity, apply_sc6, apply_sc12
from amber.specialists.compliance.rules.ids import CHECK_STALE_SET
from amber.specialists.compliance.rules.release import apply_sc7, apply_sc14
from amber.specialists.compliance.rules.security import apply_sc13
from amber.specialists.compliance.rules.status import decide as decide_status
from amber.specialists.compliance.rules.verdict import compute_pair
from amber.specialists.compliance.store import (
    ClaimRepo,
    DeclarationRepo,
    RequirementRepo,
    RequirementSetRec,
    RequirementSetRepo,
)
from amber.specialists.compliance.tools import build_toolset

__all__ = ["DESCRIPTIONS", "SPECIALIST", "ComplianceRulePack", "ComplianceSpecialist"]

CONFIG_DIR = Path(__file__).resolve().parents[4] / "config"
COMP_CONFIG = CONFIG_DIR / "compliance"
RULEPACK_PATH = CONFIG_DIR / "rulepacks" / "compliance.yaml"

DESCRIPTIONS: dict[str, str] = {
    "build_requirement_set": (
        "Extract specification requirements from Part 1/2/3 specs, schedules, and addenda into a "
        "stored requirement set. Do NOT use to evaluate a bidder submittal or issue an approval."
    ),
    "check_submittal": (
        "Check contractor/supplier submittal packages against a requirement set (stored or inline) "
        "with package checks and handoffs. Verdicts never grant approval or waiver."
    ),
    "check_candidate": (
        "Check one candidate product or quote in isolation against a requirement set for bid "
        "leveling or product discovery. Strictly isolated to bidder_scope_id."
    ),
}

_ALL_TYPES: tuple[str, ...] = (
    "requirement_record",
    "requirement_ambiguous",
    "requirement_conflict",
    *sorted(set(VERDICT_TO_TYPE.values())),
    "package_item_missing",
    "package_contractor_review_missing",
    "package_deviation_statement_missing",
    "document_superseded",
    "document_identity_mismatch",
    "routed_to_design_professional",
    "submittal_summary",
    "suspicious_hidden_text",
    "injection_text_quoted",
    "rfi_draft",
    "supplier_question_draft",
    "disposition_suggestion",
)


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _decision_hash(dec: Any) -> str:
    payload = dec.model_dump(mode="json") if hasattr(dec, "model_dump") else dec
    encoded = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _read_decisions_for_subjects(
    store_obj: Any, guard: ScopeGuard, subjects: Sequence[str]
) -> dict[str, str]:
    """Read HumanDecisions matching any `subject_ref`, returning `{decision_id: hash}`."""
    if store_obj is None:
        return {}
    try:
        dec_repo = store_obj.repo(DecisionRepo)
    except Exception:
        return {}
    found: dict[str, str] = {}
    for subj in dict.fromkeys(s for s in subjects if s):
        try:
            for dec in dec_repo.for_subject(guard, subj):
                found[dec.decision_id] = _decision_hash(dec)
        except Exception:
            continue
    return found


_HIDDEN_KINDS: dict[str, str] = {
    "white_text": "near_white",
    "tiny_text": "tiny_font",
    "off_page": "off_page",
    "clipped": "off_page",
    "invisible_render_mode": "zero_opacity",
}


def _hidden_hits(
    ctx: RunContext, document_id: str, issues: Sequence[IngestIssue]
) -> list[dict[str, Any]]:
    """One hit per (page, kind): the scan reports one issue per hidden run of one line."""
    found = sorted(
        {
            (issue.page_no, _HIDDEN_KINDS[issue.reason])
            for issue in issues
            if issue.kind == "hidden_text_present" and issue.reason in _HIDDEN_KINDS
        }
    )
    hits: list[dict[str, Any]] = []
    for page_no, kind in found:
        text = ctx.docs.page(document_id, page_no).text
        hits.append(
            {
                "document_id": document_id,
                "page": page_no,
                "kind": kind,
                "ordinal": 1 + sum(1 for h in hits if h["page"] == page_no),
                "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            }
        )
    return hits


def _page_evidence(
    ctx: RunContext, outcome: CoreOutcome, document_id: str, page_no: int
) -> list[str]:
    """The page the finding is about, cited by its first visible line (the hidden text itself is
    excluded from the page and can never be quoted)."""
    text = ctx.docs.page(document_id, page_no).text
    line = next((ln.strip() for ln in text.splitlines() if ln.strip()), None)
    if line is None:
        return []
    start = text.index(line)
    try:
        ev = ctx.docs.cite(
            document_id,
            Locator(page=page_no, bbox=None, char_span=(start, start + len(line))),
            line,
            side="claim",
            claim_supported="page that carries hidden text",
        )
    except EvidenceError:
        return []
    outcome.evidence[ev.evidence_id] = ev
    return [ev.evidence_id]


def _load_dict() -> tuple[list[dictionary.DictionaryEntry], str]:
    return dictionary.load(COMP_CONFIG / "dictionary.yaml")


class ComplianceRulePack:
    """Deterministic shell rules wrapping verdict/citation/security/status gates."""

    version: str = "compliance-rulepack-dev-1"

    def apply(self, outcome: CoreOutcome, ctx: RunContext) -> CoreOutcome:
        run_state: RunState = outcome.data
        verified_ev = {
            ev_id
            for ev_id, ev in outcome.evidence.items()
            if ev.verified or any(f for f in outcome.findings if ev_id in f.evidence_ids)
        }
        # SC-7 citation gate on verdict findings
        verdicts: dict[str, Verdict] = {key: v.verdict for key, v in run_state.verdicts.items()}
        req_ev = {
            key: [run_state.requirements[v.requirement_id].draft.span_evidence_id]
            for key, v in run_state.verdicts.items()
            if v.requirement_id in run_state.requirements
        }
        claim_ev = {
            key: (
                [run_state.claims[v.governing_claim_id].draft.evidence_id]
                if v.governing_claim_id and v.governing_claim_id in run_state.claims
                else []
            )
            for key, v in run_state.verdicts.items()
        }
        sc7 = apply_sc7(verdicts, req_ev, claim_ev, verified_ev)
        outcome.checks_run.extend(
            CheckRun(
                check_id=c.check_id,
                result=c.result,
                location=c.location,
                message=c.message,
            )
            for c in sc7.checks
        )
        # Apply only downgrades from SC-7 onto already-built verdict findings
        if sc7.verdict_overrides:
            for idx, finding in enumerate(outcome.findings):
                pk = finding.payload.get("pair_key")
                if isinstance(pk, str) and pk in sc7.verdict_overrides:
                    new_v = sc7.verdict_overrides[pk]
                    new_payload = {**finding.payload, "verdict": new_v}
                    outcome.findings[idx] = finding.model_copy(
                        update={
                            "type": VERDICT_TO_TYPE[new_v],
                            "payload": new_payload,
                        }
                    )

        # SC-13 hidden/injection security check
        sc13 = apply_sc13(run_state.hidden_hits, run_state.injection_hits)
        if sc13.status_floor == "blocked":
            outcome.gates.append(GateEffect(rule_id=sc13.rule_id, effect="blocked"))
        for draft in sc13.finding_drafts:
            payload = (
                PAYLOAD_BY_TYPE[draft.type].model_validate(draft.payload).model_dump(mode="json")
            )
            sids = {
                "document_id": str(payload["document_id"]),
                "page": int(payload["page"]),
                "ordinal": int(payload.get("ordinal", 1)),
            }
            fam = subject_family_for(draft.type, payload)
            fid = finding_id(draft.type, sids, [])
            if any(f.finding_id == fid for f in outcome.findings):
                continue
            hidden = draft.type == "suspicious_hidden_text"
            title = ctx.docs.document(str(payload["document_id"])).doc_type
            outcome.findings.append(
                Finding(
                    finding_id=fid,
                    subject_key=subject_key(fam, sids),
                    type=draft.type,
                    statement=(
                        f"Hidden text ({str(payload['kind']).replace('_', ' ')}) on page "
                        f"{payload['page']} of the {title} document {payload['document_id']}; "
                        "it was excluded from everything read."
                        if hidden
                        else f"{draft.type} observed on {payload['document_id']} "
                        f"p.{payload['page']}."
                    ),
                    severity=draft.severity,
                    values=[],
                    confidence=Confidence(
                        band="low",
                        value=None,
                        kind="extraction",
                        calibration="uncalibrated",
                        method="compliance security scan",
                        interval=None,
                    ),
                    evidence_ids=_page_evidence(
                        ctx, outcome, str(payload["document_id"]), int(payload["page"])
                    )
                    if hidden
                    else [],
                    payload=payload,
                )
            )

        # SC-6 / SC-12 / J6 identity checks
        sc6 = apply_sc6(run_state, RuleContext())
        sc12 = apply_sc12(run_state, RuleContext())
        for check in (*sc6.checks, *sc12.checks):
            outcome.checks_run.append(
                CheckRun(
                    check_id=check.check_id,
                    result=check.result,
                    location=check.location,
                    message=check.message,
                )
            )
        if run_state.tool != "compliance.build_requirement_set" and run_state.claims:
            j6 = apply_identity(
                run_state, RuleContext(rulepack={"identity": {"ratio_min": {"value": 90}}})
            )
            for draft in j6.finding_drafts:
                if draft.evidence_ids:
                    ev_present = [e for e in draft.evidence_ids if e in outcome.evidence]
                    if ev_present:
                        payload = (
                            PAYLOAD_BY_TYPE[draft.type]
                            .model_validate(draft.payload)
                            .model_dump(mode="json")
                        )
                        sids = {"document_ids": sorted(str(d) for d in payload["document_ids"])}
                        outcome.findings.append(
                            Finding(
                                finding_id=finding_id(draft.type, sids, ev_present),
                                subject_key=subject_key(
                                    subject_family_for(draft.type, payload), sids
                                ),
                                type=draft.type,
                                statement=(
                                    "Document product identity differs across submittal documents."
                                ),
                                severity=draft.severity,
                                values=[],
                                confidence=Confidence(
                                    band="low",
                                    value=None,
                                    kind="judgment",
                                    calibration="uncalibrated",
                                    method="compliance J6 identity",
                                    interval=None,
                                ),
                                evidence_ids=ev_present,
                                payload=payload,
                            )
                        )

        # Re-evaluate handoffs after SC-7 downgrades and J6 judgment findings (§P.3.8).
        rp_cfg = config.load_rulepack(RULEPACK_PATH)
        rctx = RuleContext(
            jurisdiction=dict(ctx.jurisdiction.values),
            rulepack=rp_cfg,
            access={"price_view": ctx.access.price_view},
            size=ctx.size,
            follow_up_parent=ctx.follow_up_parent,
        )
        post_ho, _, _ = compliance_handoffs.plan(
            run_state,
            findings=outcome.findings,
            result_id=ctx.run_id,
            rctx=rctx,
        )
        existing_reasons = {h.reason_code for h in outcome.handoff_requests}
        for h in post_ho:
            if h.reason_code not in existing_reasons:
                outcome.handoff_requests.append(h)
                existing_reasons.add(h.reason_code)

        # Evaluate SC-18 status decision alongside shell's own rules
        blocking_oi = any(item.blocking for item in outcome.open_items)
        status_floor: Any = (
            "blocked"
            if any(g.effect == "blocked" for g in outcome.gates)
            else ("partial" if outcome.budget_exhausted else None)
        )
        decided, _ = decide_status(
            status_floor=status_floor,
            budget_exhausted=outcome.budget_exhausted,
            unchecked_requirement_ids=set(run_state.unchecked_requirement_ids),
            blocking_open_items=blocking_oi,
            errors=[],
            findings_present=bool(outcome.findings),
        )
        if (
            ctx.tool == "compliance.check_submittal"
            and decided == "complete"
            and reads_whole_documents(ctx, run_state)
            and run_state.verdicts
            and all(verdict.verdict == "cannot_assess" for verdict in run_state.verdicts.values())
        ):
            decided = "partial"
        if decided in ("partial", "needs_human", "blocked", "abstained"):
            outcome.status = decided
        return outcome


def _quote(outcome: CoreOutcome, evidence_id: str) -> str:
    """`p.N "line"` of cited evidence; the line is left to the evidence view when it holds a word
    a statement may never carry."""
    ev = outcome.evidence.get(evidence_id)
    if ev is None or ev.locator is None:
        return "(see evidence)"
    shown = "(see evidence)" if linter.check(ev.quote) else f'"{ev.quote}"'
    return f"p.{ev.locator.page} {shown}"


def _unmapped_statement(
    req: RequirementRecord, quoted: Sequence[ClaimRecord], outcome: CoreOutcome
) -> str:
    required = f"Specification {_quote(outcome, req.draft.span_evidence_id)}."
    if not quoted:
        return (
            f"Undeterminable: {req.draft.term}. {required} No statement about it was found in "
            "the datasheet or submittal documents (this check does not read quotes)."
        )
    offered = "; ".join(_quote(outcome, c.draft.evidence_id) for c in quoted)
    return (
        f"Undeterminable by rule: {req.draft.term}. {required} Supplier documents state: "
        f"{offered}. A person must compare them."
    )


@register_specialist
class ComplianceSpecialist(BaseSpecialist):
    """Spec and submittal compliance specialist (`spec_submittal_compliance`)."""

    id: ClassVar[SpecialistId] = "spec_submittal_compliance"
    version: ClassVar[str] = "1.0.0"
    max_parallel_units = 3
    tools: ClassVar[Mapping[str, ToolEntry]] = {
        "compliance.build_requirement_set": ToolEntry(
            task_model=BuildRequirementSetTask,
            result_types=(
                "requirement_record",
                "requirement_ambiguous",
                "requirement_conflict",
                "rfi_draft",
                "suspicious_hidden_text",
                "injection_text_quoted",
            ),
            size_default="medium",
            description=DESCRIPTIONS["build_requirement_set"],
        ),
        "compliance.check_submittal": ToolEntry(
            task_model=CheckSubmittalTask,
            result_types=_ALL_TYPES,
            size_default="medium",
            description=DESCRIPTIONS["check_submittal"],
        ),
        "compliance.check_candidate": ToolEntry(
            task_model=CheckCandidateTask,
            result_types=tuple(
                t
                for t in _ALL_TYPES
                if not t.startswith("package_") and t != "disposition_suggestion"
            ),
            size_default="small",
            description=DESCRIPTIONS["check_candidate"],
        ),
    }

    def __init__(self) -> None:
        self._states: dict[str, RunState] = {}
        self._memory_sets: dict[str, tuple[RequirementSetRec, list[RequirementRecord]]] = {}
        self._rules_pack = ComplianceRulePack()
        self._code_only = False

    def toolset(self, ctx: RunContext) -> ToolSet:
        state = self._states.get(ctx.run_id) or RunState(tool=ctx.tool, task=dict(ctx.request.task))
        phase = current_phase()
        phase_name = phase.toolset_phase if phase is not None else "claims"
        if reads_whole_documents(ctx, state):
            # No parameter to look up: the code steps read the documents (extract.py).
            return ToolSet.empty()
        return build_toolset(ctx, state, phase_name)

    def pipeline(self, tool: str) -> PipelineSpec:
        return (CODE_PIPELINES if self._code_only else PIPELINES)[tool]

    def rules(self) -> ComplianceRulePack:
        return self._rules_pack

    async def pre_core(self, tool: str, task: StrictModel, ctx: RunContext) -> Any:
        # 1. Policy gate: private LOCAL_ONLY refuses ONLINE mode (§P.3.4 #1)
        if ctx.profile.location_policy == "LOCAL_ONLY" and ctx.request.mode == "ONLINE":
            return self.policy_blocked(ctx, "LOCAL_ONLY profile prohibits ONLINE mode")

        # 2. Candidate scope gate (§P.3.4 #2)
        if tool == "compliance.check_candidate":
            ctask = cast(CheckCandidateTask, task)
            if ctask.bidder_scope_id is not None:
                for doc_id in ctask.candidate_document_ids:
                    rec = ctx.docs.document(doc_id)
                    if rec.scope_id != ctask.bidder_scope_id:
                        raise CandidateScopeMismatch(
                            f"candidate document {doc_id!r} scope {rec.scope_id!r} != "
                            f"bidder_scope_id {ctask.bidder_scope_id!r}"
                        )

        # Load config metadata
        _, dict_ver = _load_dict()
        dict_hash = _file_sha256(COMP_CONFIG / "dictionary.yaml")
        must_cfg = config.load_must_check(COMP_CONFIG / "must_check.yaml")
        must_hash = _file_sha256(COMP_CONFIG / "must_check.yaml")
        std_hash = _file_sha256(COMP_CONFIG / "standards_allowlist.yaml")
        safety_hash = _file_sha256(COMP_CONFIG / "safety_categories.yaml")
        rp_cfg = config.load_rulepack(RULEPACK_PATH)
        rp_hash = _file_sha256(RULEPACK_PATH)
        raw_eq = getattr(task, "equipment_class", None)
        eq_class: EquipmentClass = cast(
            EquipmentClass, str(raw_eq) if raw_eq is not None else "other"
        )
        raw_item = getattr(task, "item_id", None)
        item_id: str | None = str(raw_item) if raw_item is not None else None
        if item_id is None and isinstance(task, CheckSubmittalTask):
            offered = task.offered_items
            item_id = str(offered[0].item_id) if offered else None

        must_params = [
            e.parameter for e in must_cfg.equipment_classes.get(eq_class, []) if e.required
        ]

        prec_val = ctx.jurisdiction.values.get("document_precedence")
        prec_hash = ctx.jurisdiction.hash

        source_hashes: dict[str, str] = {}
        doc_routes: dict[str, str] = {}
        hidden_hits: list[dict[str, Any]] = []
        injection_hits: list[dict[str, Any]] = []
        ingest_cfg = load_ingest_config()

        for doc_id in ctx.request.document_ids:
            try:
                drec = ctx.docs.document(doc_id)
                if drec.scope_id not in ctx.scope_ids:
                    continue
                source_hashes[doc_id] = drec.document_version_hash
                if (drec.page_count or 0) >= 1:
                    pg = ctx.docs.page(doc_id, 1)
                    doc_routes[doc_id] = pg.route
                    if drec.path is not None:
                        hidden_hits.extend(
                            _hidden_hits(
                                ctx, doc_id, scan_issues(drec, Path(drec.path), ingest_cfg)
                            )
                        )
            except Exception:
                continue

        req_set_id = getattr(task, "requirement_set_id", None)
        needs_build = True
        rebuilt_stale = False
        loaded_reqs: dict[str, RequirementRecord] = {}
        stored_req_findings: dict[str, tuple[str, str]] = {}
        stored_req_set_result_id: str | None = None
        checks: list[ModelCheckRun] = []

        if req_set_id is not None:
            found_set, found_reqs, found_req_fids = self._lookup_requirement_set(req_set_id, ctx)
            if found_set is None:
                raise RequirementSetNotFound(req_set_id)
            eq_class = found_set.equipment_class
            stored_req_set_result_id = found_set.result_id
            if item_id is None:
                item_id = found_set.item_id
            if found_set.freshness == "fresh":
                needs_build = False
                loaded_reqs = {r.requirement_id: r for r in found_reqs}
                stored_req_findings = found_req_fids
            else:
                needs_build = True
                rebuilt_stale = True
                checks.append(
                    ModelCheckRun(
                        check_id=CHECK_STALE_SET,
                        result="fail",
                        location=req_set_id,
                        message="STALE_INPUT; rebuilt",
                    )
                )

        run_state = RunState(
            tool=tool,
            task=task.model_dump(mode="json"),
            requirement_set_id=req_set_id,
            stored_req_set_result_id=stored_req_set_result_id,
            stored_req_findings=stored_req_findings,
            equipment_class=eq_class,
            item_id=item_id,
            needs_build=needs_build,
            rebuilt_from_stale=rebuilt_stale,
            source_doc_hashes=source_hashes,
            doc_routes=doc_routes,
            precedence_rule=str(prec_val) if prec_val is not None else None,
            precedence_hash=prec_hash,
            dictionary_version=dict_ver,
            dictionary_hash=dict_hash,
            rule_pack_version=str(rp_cfg.get("version", "compliance-rulepack-dev-1")),
            rule_pack_hash=rp_hash,
            standards_hash=std_hash,
            safety_categories_hash=safety_hash,
            must_check_hash=must_hash,
            must_check_parameters=must_params,
            requirements=loaded_reqs,
            hidden_hits=hidden_hits,
            injection_hits=injection_hits,
            checks=checks,
        )
        # Keep rule context info accessible (R10 follow_up_parent from ctx.follow_up_parent)
        self._states[ctx.run_id] = run_state
        return run_state

    def _lookup_requirement_set(
        self, req_set_id: str, ctx: RunContext
    ) -> tuple[RequirementSetRec | None, list[RequirementRecord], dict[str, tuple[str, str]]]:
        try:
            set_repo = ctx.store.repo(RequirementSetRepo)
            req_repo = ctx.store.repo(RequirementRepo)
        except (AttributeError, TypeError, NotImplementedError):
            mem = self._memory_sets.get(req_set_id)
            if mem is None:
                return None, [], {}
            return mem[0], list(mem[1]), {}

        guard = ScopeGuard.for_run(ctx.scope_ids, ctx.access)
        found = set_repo.find_in_scopes(guard, sorted(ctx.scope_ids), req_set_id)
        if found is None:
            mem = self._memory_sets.get(req_set_id)
            if mem is None:
                return None, [], {}
            return mem[0], list(mem[1]), {}
        sid, rset = found
        reqs = req_repo.list_for_set(guard, sid, req_set_id)
        fids_by_req = req_repo.finding_ids_for_set(guard, sid, req_set_id)
        stored_req_findings: dict[str, tuple[str, str]] = {}
        try:
            frepo = ctx.store.repo(FindingRepo)
        except Exception:
            frepo = None
        for rid, fid in fids_by_req.items():
            fhash = fid
            if frepo is not None:
                try:
                    fhash = output_hash(frepo.get(guard, fid))
                except Exception:
                    fhash = fid
            stored_req_findings[rid] = (fid, fhash)
        return rset, reqs, stored_req_findings

    def plan_core(self, ctx: RunContext) -> CorePlan:
        """Phases per tool/freshness; on Medium/Large fans out claims per supplier doc."""
        state = self._states.get(ctx.run_id)
        # The shell asks for `pipeline(tool)` right after this plan, with no await between.
        self._code_only = state is not None and reads_whole_documents(ctx, state)
        if ctx.tool == "compliance.build_requirement_set":
            return CorePlan(
                phases=[
                    Phase(
                        name="build",
                        toolset_phase="build",
                        prompt_ids=["system", "atomize", "type_requirement", "addendum"],
                        budget_share=Decimal("1.0"),
                    )
                ],
                units=None,
            )

        needs_build = state.needs_build if state is not None else True
        claims_share = Decimal("0.45") if needs_build else Decimal("0.90")

        units: list[CoreUnit] | None = None
        if state is not None and ctx.size in ("medium", "large"):
            raw_docs = (
                state.task.get("submittal_document_ids")
                if state.tool == "compliance.check_submittal"
                else state.task.get("candidate_document_ids")
            )
            supplier_docs = (
                [str(d) for d in cast("list[Any]", raw_docs)] if isinstance(raw_docs, list) else []
            )
            build_docs: list[str] = []
            for key in ("spec_document_ids", "drawing_document_ids", "addendum_document_ids"):
                raw_bdocs = state.task.get(key)
                if isinstance(raw_bdocs, list):
                    build_docs.extend(str(d) for d in cast("list[Any]", raw_bdocs))
            req_scopes: set[str] = set()
            for bdoc in build_docs:
                try:
                    s = ctx.docs.document(bdoc).scope_id
                    if s in ctx.scope_ids:
                        req_scopes.add(s)
                except Exception:
                    continue
            if state.persisted_requirement_set_scope and (
                state.persisted_requirement_set_scope in ctx.scope_ids
            ):
                req_scopes.add(state.persisted_requirement_set_scope)

            valid_supplier: list[tuple[str, str, int]] = []
            for sdoc in supplier_docs:
                try:
                    drec = ctx.docs.document(sdoc)
                    if drec.scope_id not in ctx.scope_ids:
                        continue
                    pages = max(1, int(ctx.docs.page_count(sdoc)))
                    valid_supplier.append((sdoc, drec.scope_id, pages))
                except Exception:
                    continue

            if valid_supplier:
                total_pages = sum(p for _, _, p in valid_supplier)
                units = []
                for sdoc, dscope, pages in valid_supplier:
                    share = claims_share * Decimal(pages) / Decimal(total_pages)
                    units.append(
                        CoreUnit(
                            unit_id=sdoc,
                            scope_ids=frozenset({dscope} | req_scopes),
                            sub_budget=ctx.budget.child(share=share),
                        )
                    )

        claims_phase = Phase(
            name="claims",
            toolset_phase="claims",
            prompt_ids=["system", "extract_claim", "identity", "map_declaration"],
            budget_share=claims_share,
            per_unit=bool(units),
        )
        reread_phase = Phase(
            name="reread",
            toolset_phase="reread",
            prompt_ids=["system", "targeted_reread"],
            budget_share=Decimal("0.10"),
            guard="must_check_without_claim",
        )
        if needs_build:
            phases = [
                Phase(
                    name="build",
                    toolset_phase="build",
                    prompt_ids=["system", "atomize", "type_requirement", "addendum"],
                    budget_share=Decimal("0.45"),
                ),
                claims_phase,
                reread_phase,
            ]
        else:
            phases = [claims_phase, reread_phase]
        return CorePlan(phases=phases, units=units)

    async def post_core(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> CoreOutcome:
        run_state: RunState = outcome.data
        outcome.checks_run.extend(
            CheckRun(
                check_id=c.check_id,
                result=c.result,
                location=c.location,
                message=c.message,
            )
            for c in run_state.checks
        )

        # Ensure cited requirement evidence exists in outcome.evidence (including stored sets)
        for req in run_state.requirements.values():
            ev_id = req.draft.span_evidence_id
            if ev_id not in outcome.evidence and run_state.source_doc_hashes:
                first_doc = next(iter(run_state.source_doc_hashes))
                try:
                    page_text = ctx.docs.page(first_doc, 1).text
                    lines = [ln.strip() for ln in page_text.splitlines() if ln.strip()]
                    quote = next(
                        (ln for ln in lines if req.draft.term.casefold() in ln.casefold()),
                        lines[0] if lines else req.draft.term,
                    )
                    pos = page_text.find(quote)
                    loc = (
                        Locator(page=1, bbox=None, char_span=(pos, pos + len(quote)))
                        if pos >= 0
                        else Locator(
                            page=1,
                            bbox=None,
                            char_span=(0, min(len(page_text), max(1, len(quote)))),
                        )
                    )
                    ev = ctx.docs.cite(
                        first_doc,
                        loc,
                        quote=quote,
                        claim_supported=f"requirement:{req.draft.parameter}",
                    )
                    outcome.evidence[ev_id] = ev.model_copy(update={"evidence_id": ev_id})
                except Exception:
                    pass

        rp_cfg = config.load_rulepack(RULEPACK_PATH)
        sc14_raw = rp_cfg.get("sc14")
        sc14_cfg = cast("dict[str, Any]", sc14_raw) if isinstance(sc14_raw, dict) else {}
        sc8_raw = rp_cfg.get("sc8")
        sc8_cfg = cast("dict[str, Any]", sc8_raw) if isinstance(sc8_raw, dict) else {}

        def _rp_val(section: dict[str, Any], key: str, default: object) -> object:
            entry = section.get(key)
            if isinstance(entry, dict):
                typed_entry = cast("dict[str, object]", entry)
                val = typed_entry.get("value")
                return default if val is None else val
            return default

        compliant_lb = Decimal(str(_rp_val(sc14_cfg, "compliant_lb", "0.90")))
        adverse_lb = Decimal(str(_rp_val(sc14_cfg, "adverse_lb", "0.70")))
        agreement_min = Decimal(str(_rp_val(sc8_cfg, "agreement_min", "0.6667")))
        cal_raw = _rp_val(sc14_cfg, "calibration_file", "")
        calibration_map: dict[str, Decimal] | None = None
        if isinstance(cal_raw, str) and Path(cal_raw).is_file():
            cal_json: object = json.loads(Path(cal_raw).read_text(encoding="utf-8"))
            if isinstance(cal_json, dict):
                typed_cal = cast("dict[str, object]", cal_json)
                calibration_map = {
                    str(k): Decimal(str(v))
                    for k, v in typed_cal.items()
                    if isinstance(v, (int, float, str))
                }
        cap_downgrade = ctx.profile.kind == "private" or ctx.profile.location_policy == "LOCAL_ONLY"

        entries_by_param = {e.parameter: e for e in _load_dict()[0]}
        tool_short = tool.split(".")[-1]

        if tool in ("compliance.check_submittal", "compliance.check_candidate"):
            claims_by_param: dict[str, list[ClaimRecord]] = {}
            for claim in sorted(run_state.claims.values(), key=lambda c: c.claim_id):
                claims_by_param.setdefault(claim.draft.parameter, []).append(claim)

            lineage_ids = sorted(run_state.claims) or ["none"]
            ok = ids.offered_key(tool_short, run_state.task, run_state.item_id, lineage_ids)
            for req in sorted(run_state.requirements.values(), key=lambda r: r.requirement_id):
                matching_claims = claims_by_param.get(req.draft.parameter, [])
                ver = compute_pair(
                    req,
                    matching_claims,
                    list(run_state.declarations.values()),
                    entries_by_param.get(req.draft.parameter),
                    {"offered_key": ok},
                )
                if ver is None:
                    continue
                run_state.verdicts[ver.pair_key] = ver
                vtype = VERDICT_TO_TYPE[ver.verdict]
                gov_claim = (
                    run_state.claims.get(ver.governing_claim_id) if ver.governing_claim_id else None
                )
                quoted = [
                    run_state.claims[c] for c in run_state.offered_for.get(req.requirement_id, [])
                ]
                if gov_claim is None and quoted:
                    gov_claim = quoted[0]
                ev_ids = [req.draft.span_evidence_id]
                if gov_claim is not None:
                    ev_ids.append(gov_claim.draft.evidence_id)
                ev_ids.extend(c.draft.evidence_id for c in quoted)
                ev_ids = [e for e in dict.fromkeys(ev_ids) if e in outcome.evidence]
                if not ev_ids:
                    run_state.unchecked_requirement_ids.add(req.requirement_id)
                    continue

                payload_dict: dict[str, Any] = {
                    "offered_key": ok,
                    "pair_key": ver.pair_key,
                    "requirement_id": req.requirement_id,
                    "requirement_set_id": req.requirement_set_id,
                    "offered_item_id": run_state.item_id,
                    "product_id": run_state.task.get("product_id"),
                    "origin": run_state.task.get("origin"),
                    "submittal_id": run_state.task.get("submittal_id"),
                    "parameter": req.draft.parameter,
                    "operator": req.draft.operator,
                    "required_value": req.draft.value,
                    "required_unit": req.draft.unit,
                    "required_condition": req.draft.condition.model_dump(mode="json"),
                    "offered_value": gov_claim.draft.value if gov_claim else None,
                    "offered_unit": gov_claim.draft.unit if gov_claim else None,
                    "offered_condition": (
                        gov_claim.draft.condition.model_dump(mode="json") if gov_claim else None
                    ),
                    "offered_qualifier": gov_claim.draft.qualifier if gov_claim else None,
                    "normalized_required": req.normalized_value,
                    "normalized_offered": (
                        ver.comparison.normalized_offered if ver.comparison else None
                    ),
                    "margin": ver.comparison.margin if ver.comparison else None,
                    "verdict": ver.verdict,
                    "evidence_rank": gov_claim.evidence_rank if gov_claim else None,
                    "declared_ref": ver.declared_ref,
                    "safety_class": req.safety_class,
                    "must_check": req.must_check,
                    "precedence_rule": run_state.precedence_rule,
                    "computation_id": ver.comparison.computation_id
                    if ver.comparison
                    else "cmp-none",
                    "value_unverified": gov_claim.unverified if gov_claim else False,
                    "reason": ver.comparison.reason if ver.comparison else ver.verdict,
                }
                model = PAYLOAD_BY_TYPE[vtype].model_validate(payload_dict)
                pj = model.model_dump(mode="json")
                fam = subject_family_for(vtype, pj)
                sids = {"requirement_id": req.requirement_id, "offered_key": ok}
                sev = "review" if quoted else SEVERITY.get(vtype, "info")
                verified_all = bool(ev_ids) and all(
                    e in outcome.evidence and outcome.evidence[e].verified for e in ev_ids
                )
                claim_agreement = (
                    Decimal(str(gov_claim.agreement)) if gov_claim is not None else Decimal("1")
                )
                primary_ev = (
                    outcome.evidence.get(gov_claim.draft.evidence_id)
                    if gov_claim is not None
                    else outcome.evidence.get(req.draft.span_evidence_id)
                )
                ev_tier = str(primary_ev.tier) if primary_ev is not None else "document_text"
                qualifier = str(gov_claim.draft.qualifier) if gov_claim is not None else "firm"
                sc14_band, sc14_reason = apply_sc14(
                    verified_all=verified_all,
                    agreement=claim_agreement,
                    tier=ev_tier,
                    qualifier=qualifier,
                    judgment=ver.depends_on_judgment,
                    capability_downgrade=cap_downgrade,
                    calibration=calibration_map,
                    verdict_class="compliant" if ver.verdict == "compliant" else "adverse",
                    compliant_lb=compliant_lb,
                    adverse_lb=adverse_lb,
                    agreement_min=agreement_min,
                )
                outcome.findings.append(
                    Finding(
                        finding_id=finding_id(vtype, sids, ev_ids),
                        subject_key=subject_key(fam, sids),
                        type=vtype,
                        statement=_unmapped_statement(req, quoted, outcome)
                        if req.draft.operator == "text_judgment"
                        and req.draft.parameter == "unmapped"
                        else f"Requirement {req.requirement_id} evaluated as {ver.verdict}.",
                        severity=sev,  # type: ignore[arg-type]
                        values=model.to_values(
                            {
                                "required_value": [req.draft.span_evidence_id]
                                if req.draft.span_evidence_id in outcome.evidence
                                else [],
                                "offered_value": [gov_claim.draft.evidence_id]
                                if gov_claim and gov_claim.draft.evidence_id in outcome.evidence
                                else [],
                            }
                        ),
                        confidence=Confidence(
                            band=cast("Literal['low', 'medium', 'high']", sc14_band),
                            value=None,
                            kind="judgment" if ver.depends_on_judgment else "extraction",
                            calibration="measured" if sc14_reason == "measured" else "uncalibrated",
                            method=f"apply_sc14 ({sc14_reason})",
                            interval=None,
                        ),
                        evidence_ids=ev_ids,
                        payload=pj,
                    )
                )
                if ver.verdict == "deviation_undisclosed":
                    outcome.open_items.append(
                        OpenItem(
                            open_item_id="OI-" + digest26([ctx.run_id, ver.pair_key, "DEVIATION"]),
                            reason_code=OpenItemReason.DEVIATION_UNDISCLOSED,
                            needed=f"Quantify or clarify deviation on {req.draft.parameter}",
                            from_role="supplier_via_human",
                            question=(
                                f"Confirm offered value for {req.draft.parameter} "
                                f"referencing {req.requirement_id}."
                            ),
                            answer_schema={
                                "offered_value": "number",
                                "unit": "string",
                                "document_id": "string",
                            },
                            blocking=True,
                            deadline=None,
                            finding_ids=[finding_id(vtype, sids, ev_ids)],
                            owner_role="submittal_reviewer",
                        )
                    )

        undetermined = [
            f.finding_id
            for f in outcome.findings
            if f.type == "verdict_cannot_assess" and f.payload.get("parameter") == "unmapped"
        ]
        if undetermined:
            outcome.open_items.append(extract.undetermined_open_item(ctx, undetermined))

        # Emit submittal_summary finding on check_submittal (§P.2.6 / §P.5 SC-HO-1 edge parent)
        if tool == "compliance.check_submittal" and run_state.verdicts:
            by_verdict: dict[Verdict, int] = {}
            for ver in run_state.verdicts.values():
                by_verdict[ver.verdict] = by_verdict.get(ver.verdict, 0) + 1
            open_blocking = sum(1 for f in outcome.findings if f.severity == "blocking")
            open_review = sum(1 for f in outcome.findings if f.severity == "review")
            sub_ev_ids = sorted({eid for f in outcome.findings for eid in f.evidence_ids})
            sub_id = str(run_state.task.get("submittal_id") or "")
            unassessed = run_state.unchecked_requirement_ids | {
                verdict.requirement_id
                for verdict in run_state.verdicts.values()
                if verdict.verdict in ("cannot_assess", "missing_evidence", "conflicting_evidence")
            }
            assessed = {
                verdict.requirement_id for verdict in run_state.verdicts.values()
            } - unassessed
            unchecked = len(unassessed)
            summary_payload = (
                PAYLOAD_BY_TYPE["submittal_summary"]
                .model_validate(
                    {
                        "submittal_id": sub_id or None,
                        "submittal_revision": run_state.task.get("submittal_revision"),
                        "item_id": run_state.item_id,
                        "open_blocking": open_blocking,
                        "open_review": open_review,
                        "by_verdict": by_verdict,
                        "review_due_date": run_state.task.get("review_due_date"),
                        "long_lead": bool(run_state.task.get("long_lead")),
                        "result_id": ctx.run_id,
                        "requirements_checked": len(assessed),
                        "requirements_unchecked": unchecked,
                    }
                )
                .model_dump(mode="json")
            )
            sum_sids = {"submittal_id": sub_id or (run_state.item_id or ctx.run_id)}
            sum_fam = subject_family_for("submittal_summary", summary_payload)
            if sub_ev_ids:
                outcome.findings.append(
                    Finding(
                        finding_id=finding_id("submittal_summary", sum_sids, sub_ev_ids),
                        subject_key=subject_key(sum_fam, sum_sids),
                        type="submittal_summary",
                        statement=(
                            f"Submittal {sub_id or ctx.run_id}: {len(assessed)} assessed, "
                            f"{unchecked} unassessed."
                        ),
                        severity="review"
                        if (unchecked or open_blocking or open_review)
                        else "info",
                        values=[],
                        confidence=Confidence(
                            band="low",
                            value=None,
                            kind="extraction",
                            calibration="uncalibrated",
                            method="compliance summary",
                            interval=None,
                        ),
                        evidence_ids=sub_ev_ids,
                        payload=summary_payload,
                    )
                )

        # Plan outbound handoffs (SC-HO-1, SC-HO-2, SC-20 open item, REVIEW_REQUESTED §P.3.8)
        rctx = RuleContext(
            jurisdiction=dict(ctx.jurisdiction.values),
            rulepack=rp_cfg,
            access={"price_view": ctx.access.price_view},
            size=ctx.size,
            follow_up_parent=ctx.follow_up_parent,
        )
        planned_ho, ho_open_items, ho_checks = compliance_handoffs.plan(
            run_state,
            findings=outcome.findings,
            result_id=ctx.run_id,
            rctx=rctx,
        )
        outcome.handoff_requests.extend(planned_ho)
        for chk in ho_checks:
            outcome.checks_run.append(
                CheckRun(
                    check_id=chk.check_id,
                    result=chk.result,
                    location=chk.location,
                    message=chk.message,
                )
            )
        for oidx, oidraft in enumerate(ho_open_items):
            outcome.open_items.append(
                OpenItem(
                    open_item_id="OI-" + digest26([ctx.run_id, oidraft.reason_code, str(oidx)]),
                    reason_code=OpenItemReason(oidraft.reason_code),
                    needed=oidraft.needed,
                    from_role=oidraft.from_role,
                    question=oidraft.question,
                    answer_schema=oidraft.answer_schema,
                    blocking=oidraft.blocking,
                    deadline=None,
                    finding_ids=oidraft.finding_ids,
                    owner_role=oidraft.owner_role,
                )
            )

        # Persist to specialist store if a real StoreHandle is attached
        await self._persist_store(run_state, outcome, ctx)
        return outcome

    async def _persist_store(
        self, run_state: RunState, outcome: CoreOutcome, ctx: RunContext
    ) -> None:
        rset_id = run_state.requirement_set_id
        if not rset_id:
            return
        finding_by_req = {
            f.payload["requirement_id"]: f.finding_id
            for f in outcome.findings
            if f.type == "requirement_record" and "requirement_id" in f.payload
        }
        rset = RequirementSetRec(
            requirement_set_id=rset_id,
            result_id=ctx.run_id,
            source_doc_hashes=dict(run_state.source_doc_hashes),
            precedence_hash=run_state.precedence_hash or "unset",
            dictionary_version=run_state.dictionary_version or "dict-v1",
            rule_pack_version=run_state.rule_pack_version or "rp-v1",
            equipment_class=run_state.equipment_class or "other",
            item_id=run_state.item_id,
            freshness="fresh",
            created_at=ctx.clock.now(),
        )
        req_list = list(run_state.requirements.values())
        self._memory_sets[rset_id] = (rset, req_list)

        try:
            set_repo = ctx.store.repo(RequirementSetRepo)
            req_repo = ctx.store.repo(RequirementRepo)
            claim_repo = ctx.store.repo(ClaimRepo)
            decl_repo = ctx.store.repo(DeclarationRepo)
        except (AttributeError, TypeError, NotImplementedError):
            return

        guard = ScopeGuard.for_run(ctx.scope_ids, ctx.access)
        wscope = ctx.store.write_scope
        if run_state.needs_build:
            await set_repo.save(rset, guard=guard, scope_id=wscope)
            await req_repo.save_many(guard, wscope, req_list, finding_ids=finding_by_req)
        if run_state.claims:
            await claim_repo.save_many(
                guard,
                wscope,
                ctx.run_id,
                run_state.source_doc_hashes,
                list(run_state.claims.values()),
            )
        if run_state.declarations:
            await decl_repo.save_many(guard, wscope, ctx.run_id, run_state.declarations)

        # Record granular staleness edges including kind="config" (R3, §P.5)
        try:
            staleness = ctx.store.repo(Staleness)
        except (AttributeError, TypeError, NotImplementedError):
            return

        req_findings: dict[str, Finding] = {}
        verdict_findings: list[Finding] = []
        package_findings: list[Finding] = []
        summary_finding: Finding | None = None
        for f in outcome.findings:
            if f.type == "requirement_record" and "requirement_id" in f.payload:
                req_findings[str(f.payload["requirement_id"])] = f
            elif f.type.startswith("verdict_"):
                verdict_findings.append(f)
            elif f.type.startswith("package_"):
                package_findings.append(f)
            elif f.type == "submittal_summary":
                summary_finding = f

        build_cfg_parents = [
            ParentRef(
                id="config/compliance/dictionary.yaml",
                kind="config",
                hash=run_state.dictionary_hash,
            ),
            ParentRef(
                id="config/compliance/must_check.yaml",
                kind="config",
                hash=run_state.must_check_hash,
            ),
        ]
        if run_state.precedence_rule and ctx.jurisdiction.id:
            build_cfg_parents.append(
                ParentRef(
                    id=f"config/jurisdictions/{ctx.jurisdiction.id}.yaml",
                    kind="config",
                    hash=run_state.precedence_hash or ctx.jurisdiction.hash,
                )
            )

        build_doc_ids: set[str] = set()
        for k in ("spec_document_ids", "drawing_document_ids", "addendum_document_ids"):
            raw_b = run_state.task.get(k)
            if isinstance(raw_b, list):
                build_doc_ids.update(str(d) for d in cast("list[Any]", raw_b))
        for rid, rf in req_findings.items():
            req_parents: list[ParentRef] = [*build_cfg_parents]
            req_rec = run_state.requirements.get(rid)
            ev_doc_id: str | None = (
                str(outcome.evidence[req_rec.draft.span_evidence_id].document_id)
                if req_rec and req_rec.draft.span_evidence_id in outcome.evidence
                else None
            )
            doc_set: set[str] = set(build_doc_ids)
            if ev_doc_id is not None:
                doc_set.add(ev_doc_id)
            for d in sorted(doc_set):
                if d in run_state.source_doc_hashes:
                    req_parents.append(
                        ParentRef(id=d, kind="document", hash=run_state.source_doc_hashes[d])
                    )
            if req_parents:
                await staleness.record_edges(
                    child=Ref(id=rf.finding_id, kind="finding"),
                    parents=req_parents,
                )

        # Requirement set row depends on build's requirement_record findings (§P.5)
        if req_findings:
            await staleness.record_edges(
                child=Ref(id=rset_id, kind="requirement_set"),
                parents=[
                    ParentRef(id=rf.finding_id, kind="finding", hash=output_hash(rf))
                    for rf in req_findings.values()
                ],
            )

        verdict_cfg_parents = [
            ParentRef(
                id="config/rulepacks/compliance.yaml",
                kind="config",
                hash=run_state.rule_pack_hash,
            ),
            ParentRef(
                id="config/compliance/standards_allowlist.yaml",
                kind="config",
                hash=run_state.standards_hash,
            ),
            ParentRef(
                id="config/compliance/safety_categories.yaml",
                kind="config",
                hash=run_state.safety_categories_hash,
            ),
        ]
        supplier_doc_ids: list[str] = []
        for k in ("submittal_document_ids", "candidate_document_ids"):
            raw_s = run_state.task.get(k)
            if isinstance(raw_s, list):
                supplier_doc_ids.extend(str(d) for d in cast("list[Any]", raw_s))
        submittal_id = str(run_state.task.get("submittal_id") or "")
        pkg_decision_refs = _read_decisions_for_subjects(
            ctx.store,
            guard,
            [submittal_id, run_state.item_id or "", run_state.requirement_set_id or ""],
        )
        for did, dhash in pkg_decision_refs.items():
            run_state.decisions_read[did] = (did, dhash)

        for vf in verdict_findings:
            v_parents: list[ParentRef] = [*verdict_cfg_parents]
            v_rid = str(vf.payload.get("requirement_id") or "")
            if v_rid in req_findings:
                rf = req_findings[v_rid]
                v_parents.append(ParentRef(id=rf.finding_id, kind="finding", hash=output_hash(rf)))
            elif v_rid in run_state.stored_req_findings:
                sfid, shash = run_state.stored_req_findings[v_rid]
                v_parents.append(ParentRef(id=sfid, kind="finding", hash=shash))
            elif v_rid in run_state.requirements:
                # Requirement comes from an in-memory set; depend on spec docs/set if present
                for d in sorted(build_doc_ids):
                    if d in run_state.source_doc_hashes:
                        v_parents.append(
                            ParentRef(id=d, kind="document", hash=run_state.source_doc_hashes[d])
                        )
            # Every supplier doc & declaration transmittal read for claims in this run
            decl_doc_ids = [decl.document_id for decl in run_state.declarations.values()]
            for d in sorted({*supplier_doc_ids, *decl_doc_ids}):
                if d in run_state.source_doc_hashes:
                    v_parents.append(
                        ParentRef(id=d, kind="document", hash=run_state.source_doc_hashes[d])
                    )
            pair_key = str(vf.payload.get("pair_key") or "")
            pair_decs = {
                **pkg_decision_refs,
                **_read_decisions_for_subjects(
                    ctx.store,
                    guard,
                    [vf.subject_key, vf.finding_id, pair_key, v_rid],
                ),
            }
            for did, dhash in sorted(pair_decs.items()):
                run_state.decisions_read[did] = (did, dhash)
                v_parents.append(ParentRef(id=did, kind="decision", hash=dhash))
            if v_parents:
                await staleness.record_edges(
                    child=Ref(id=vf.finding_id, kind="finding"),
                    parents=v_parents,
                )

        # package_* findings depend on transmittal + submittal docs & SD-list req finding (§P.5)
        pkg_doc_ids = sorted(
            {*supplier_doc_ids, *(d.document_id for d in run_state.declarations.values())}
        )
        sd_req_parents: list[ParentRef] = []
        for rid, rf in sorted(req_findings.items()):
            req_obj = run_state.requirements.get(rid)
            param = req_obj.draft.parameter.casefold() if req_obj else ""
            if "sd" in param or "submittal" in param:
                sd_req_parents.append(
                    ParentRef(id=rf.finding_id, kind="finding", hash=output_hash(rf))
                )
        for rid, (sfid, shash) in sorted(run_state.stored_req_findings.items()):
            req_obj = run_state.requirements.get(rid)
            param = req_obj.draft.parameter.casefold() if req_obj else ""
            if "sd" in param or "submittal" in param:
                sd_req_parents.append(ParentRef(id=sfid, kind="finding", hash=shash))
        if not sd_req_parents:
            sd_req_parents = [
                *(
                    ParentRef(id=rf.finding_id, kind="finding", hash=output_hash(rf))
                    for _, rf in sorted(req_findings.items())
                ),
                *(
                    ParentRef(id=sfid, kind="finding", hash=shash)
                    for _, (sfid, shash) in sorted(run_state.stored_req_findings.items())
                ),
            ]
        for pf in package_findings:
            p_parents: list[ParentRef] = [
                ParentRef(id=d, kind="document", hash=run_state.source_doc_hashes[d])
                for d in pkg_doc_ids
                if d in run_state.source_doc_hashes
            ]
            prid = pf.payload.get("requirement_id")
            if isinstance(prid, str) and prid in req_findings:
                rf = req_findings[prid]
                p_parents.append(ParentRef(id=rf.finding_id, kind="finding", hash=output_hash(rf)))
            elif isinstance(prid, str) and prid in run_state.stored_req_findings:
                sfid, shash = run_state.stored_req_findings[prid]
                p_parents.append(ParentRef(id=sfid, kind="finding", hash=shash))
            else:
                p_parents.extend(sd_req_parents)
            if p_parents:
                await staleness.record_edges(
                    child=Ref(id=pf.finding_id, kind="finding"),
                    parents=p_parents,
                )

        if summary_finding is not None:
            sum_parents = [
                ParentRef(id=f.finding_id, kind="finding", hash=output_hash(f))
                for f in [*verdict_findings, *package_findings]
            ]
            if sum_parents:
                await staleness.record_edges(
                    child=Ref(id=summary_finding.finding_id, kind="finding"),
                    parents=sum_parents,
                )
            for hr in outcome.handoff_requests:
                if hr.reason_code == "SC-HO-1":
                    await staleness.record_edges(
                        child=Ref(id=f"H-{ctx.run_id}-SC-HO-1", kind="handoff"),
                        parents=[
                            ParentRef(
                                id=summary_finding.finding_id,
                                kind="finding",
                                hash=output_hash(summary_finding),
                            )
                        ],
                    )

        # Keep result-level config edge for whole-run provenance
        if outcome.findings:
            await staleness.record_edges(
                child=Ref(id=ctx.run_id, kind="result"),
                parents=[*build_cfg_parents, *verdict_cfg_parents],
            )

    def assemble(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> Envelope:
        env = super().assemble(tool, outcome, ctx)
        run_state: RunState = outcome.data
        deps = list(env.depends_on)
        seen = {(d.kind, d.ref_id) for d in deps}

        cfg_deps = (
            (
                "config/compliance/dictionary.yaml",
                run_state.dictionary_version or "1",
                run_state.dictionary_hash,
            ),
            ("config/compliance/must_check.yaml", "1", run_state.must_check_hash),
            ("config/compliance/standards_allowlist.yaml", "1", run_state.standards_hash),
            ("config/compliance/safety_categories.yaml", "1", run_state.safety_categories_hash),
        )
        for path_str, ver, chash in cfg_deps:
            if chash and ("config", path_str) not in seen:
                deps.append(
                    DependsOn(ref_id=path_str, kind="config", version=ver, content_hash=chash)
                )
                seen.add(("config", path_str))

        if run_state.requirement_set_id and ("result", run_state.requirement_set_id) not in seen:
            deps.append(
                DependsOn(
                    ref_id=run_state.stored_req_set_result_id or run_state.requirement_set_id,
                    kind="result",
                    version="1",
                    content_hash=digest26(
                        [run_state.requirement_set_id, run_state.precedence_hash]
                    ),
                )
            )
            seen.add(("result", run_state.requirement_set_id))
        for did, (_, dhash) in sorted(run_state.decisions_read.items()):
            if ("decision", did) not in seen:
                deps.append(
                    DependsOn(ref_id=did, kind="decision", version=None, content_hash=dhash)
                )
                seen.add(("decision", did))
        return env.model_copy(update={"depends_on": deps})


# Register agent specs per phase with versioned prompts (§P.3.4, §P.4)
for _phase_name in ("build", "claims", "reread"):
    register_agent_spec(
        "spec_submittal_compliance",
        AgentSpec(
            role=RoleAlias.MID,
            claim_role=RoleAlias.MID,
            prompts=COMPLIANCE_PROMPTS,
        ),
        phase=_phase_name,
    )

SPECIALIST = ComplianceSpecialist()
