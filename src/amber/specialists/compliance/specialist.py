"""ComplianceSpecialist(BaseSpecialist): plan_core phases, hooks, rules, and persistence."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar, cast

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
from amber.core.ingest import load_ingest_config, scan_issues
from amber.core.specialist import (
    BaseSpecialist,
    CorePlan,
    Phase,
    RunContext,
    ToolEntry,
    register_specialist,
)
from amber.core.store import ParentRef, Ref, ScopeGuard, Staleness
from amber.core.tools import ToolSet
from amber.specialists.compliance.assemble import SEVERITY
from amber.specialists.compliance.domain import config, dictionary, ids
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
from amber.specialists.compliance.pipeline import PIPELINES
from amber.specialists.compliance.prompts import COMPLIANCE_PROMPTS
from amber.specialists.compliance.rules.admissibility import apply_identity, apply_sc6, apply_sc12
from amber.specialists.compliance.rules.ids import CHECK_STALE_SET
from amber.specialists.compliance.rules.release import apply_sc7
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
            outcome.findings.append(
                Finding(
                    finding_id=finding_id(draft.type, sids, []),
                    subject_key=subject_key(fam, sids),
                    type=draft.type,
                    statement=(
                        f"{draft.type} observed on {payload['document_id']} p.{payload['page']}."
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
                    evidence_ids=[],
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
        if decided in ("partial", "needs_human", "blocked", "abstained"):
            outcome.status = decided
        return outcome


@register_specialist
class ComplianceSpecialist(BaseSpecialist):
    """Spec and submittal compliance specialist (`spec_submittal_compliance`)."""

    id: ClassVar[SpecialistId] = "spec_submittal_compliance"
    version: ClassVar[str] = "1.0.0"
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

    def toolset(self, ctx: RunContext) -> ToolSet:
        state = self._states.get(ctx.run_id) or RunState(tool=ctx.tool, task=dict(ctx.request.task))
        phase = current_phase()
        phase_name = phase.toolset_phase if phase is not None else "claims"
        return build_toolset(ctx, state, phase_name)

    def pipeline(self, tool: str) -> PipelineSpec:
        return PIPELINES[tool]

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
            EquipmentClass, str(raw_eq) if raw_eq is not None else "generator_diesel"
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
                        issues = scan_issues(drec, Path(drec.path), ingest_cfg)
                        for issue in issues:
                            if "hidden" in issue.kind:
                                hidden_hits.append(
                                    {
                                        "document_id": doc_id,
                                        "page": issue.page_no,
                                        "kind": "tiny_font",
                                        "text_sha256": hashlib.sha256(
                                            pg.text.encode("utf-8")
                                        ).hexdigest(),
                                    }
                                )
            except Exception:
                continue

        req_set_id = getattr(task, "requirement_set_id", None)
        needs_build = True
        rebuilt_stale = False
        loaded_reqs: dict[str, RequirementRecord] = {}
        checks: list[ModelCheckRun] = []

        if req_set_id is not None:
            found_set, found_reqs = self._lookup_requirement_set(req_set_id, ctx)
            if found_set is None:
                raise RequirementSetNotFound(req_set_id)
            eq_class = found_set.equipment_class
            if item_id is None:
                item_id = found_set.item_id
            if found_set.freshness == "fresh":
                needs_build = False
                loaded_reqs = {r.requirement_id: r for r in found_reqs}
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
    ) -> tuple[RequirementSetRec | None, list[RequirementRecord]]:
        try:
            set_repo = ctx.store.repo(RequirementSetRepo)
            req_repo = ctx.store.repo(RequirementRepo)
        except (AttributeError, TypeError, NotImplementedError):
            mem = self._memory_sets.get(req_set_id)
            if mem is None:
                return None, []
            return mem[0], list(mem[1])

        guard = ScopeGuard.for_run(ctx.scope_ids, ctx.access)
        found = set_repo.find_in_scopes(guard, sorted(ctx.scope_ids), req_set_id)
        if found is None:
            mem = self._memory_sets.get(req_set_id)
            if mem is None:
                return None, []
            return mem[0], list(mem[1])
        sid, rset = found
        reqs = req_repo.list_for_set(guard, sid, req_set_id)
        return rset, reqs

    def plan_core(self, ctx: RunContext) -> CorePlan:
        """Phases per tool/freshness; B4 uses `units=None` (R7, R8; B7 adds unit fan-out)."""
        state = self._states.get(ctx.run_id)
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
        if needs_build:
            phases = [
                Phase(
                    name="build",
                    toolset_phase="build",
                    prompt_ids=["system", "atomize", "type_requirement", "addendum"],
                    budget_share=Decimal("0.45"),
                ),
                Phase(
                    name="claims",
                    toolset_phase="claims",
                    prompt_ids=["system", "extract_claim", "identity", "map_declaration"],
                    budget_share=Decimal("0.45"),
                ),
                Phase(
                    name="reread",
                    toolset_phase="reread",
                    prompt_ids=["system", "targeted_reread"],
                    budget_share=Decimal("0.10"),
                    guard="must_check_without_claim",
                ),
            ]
        else:
            phases = [
                Phase(
                    name="claims",
                    toolset_phase="claims",
                    prompt_ids=["system", "extract_claim", "identity", "map_declaration"],
                    budget_share=Decimal("0.90"),
                ),
                Phase(
                    name="reread",
                    toolset_phase="reread",
                    prompt_ids=["system", "targeted_reread"],
                    budget_share=Decimal("0.10"),
                    guard="must_check_without_claim",
                ),
            ]
        return CorePlan(phases=phases, units=None)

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
                    ev = ctx.docs.cite(
                        first_doc,
                        Locator(page=1, bbox=None),
                        claim_supported=f"requirement:{req.draft.parameter}",
                    )
                    outcome.evidence[ev_id] = ev.model_copy(update={"evidence_id": ev_id})
                except Exception:
                    pass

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
                ev_ids = [req.draft.span_evidence_id]
                if gov_claim is not None:
                    ev_ids.append(gov_claim.draft.evidence_id)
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
                sev = SEVERITY.get(vtype, "info")
                outcome.findings.append(
                    Finding(
                        finding_id=finding_id(vtype, sids, ev_ids),
                        subject_key=subject_key(fam, sids),
                        type=vtype,
                        statement=f"Requirement {req.requirement_id} evaluated as {ver.verdict}.",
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
                            band="low",
                            value=None,
                            kind="judgment" if ver.depends_on_judgment else "extraction",
                            calibration="uncalibrated",
                            method="compliance code assembly",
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
            equipment_class=run_state.equipment_class or "generator_diesel",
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

        # Record staleness edges including kind="config" (R3, §P.5)
        try:
            staleness = ctx.store.repo(Staleness)
        except (AttributeError, TypeError, NotImplementedError):
            return
        cfg_parents = [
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
            ParentRef(
                id="config/rulepacks/compliance.yaml",
                kind="config",
                hash=run_state.rule_pack_hash,
            ),
        ]
        for doc_id, doc_hash in run_state.source_doc_hashes.items():
            cfg_parents.append(ParentRef(id=doc_id, kind="document", hash=doc_hash))
        if cfg_parents and outcome.findings:
            await staleness.record_edges(
                child=Ref(id=ctx.run_id, kind="result"),
                parents=cfg_parents,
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
                    ref_id=run_state.requirement_set_id,
                    kind="result",
                    version="1",
                    content_hash=digest26(
                        [run_state.requirement_set_id, run_state.precedence_hash]
                    ),
                )
            )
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
