"""`ReviewerSpecialist` (DOC3-reviewer_challenger §P.3.5). Orchestrates only: values come from
`domain/`, `consistency/`, `rules/`, `findings.py`, `confidence.py` and `status.py`.

Sub-PR 10a ships the code-only `reviewer.check_consistency` path (§P.13 row 7): RC-9, RC-16, RC-1
and the RC-13 registry compare run in `pre_core` with no model call; `plan_core` has no units.
`review_findings` and `challenge_pairwise` (and R-CC-1 model units) arrive with the model lane
(10b): until then they are not in `tools`, so the shell answers them with SCHEMA_INVALID
(`UnknownTool`). A field the code cannot decide gets a blocking REVIEW_CHALLENGE open item.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Any, ClassVar

from amber.core.agent import CoreOutcome, PipelineSpec
from amber.core.contract.base import Severity, SpecialistId, StrictModel
from amber.core.contract.envelope import (
    CheckRun,
    DependsOn,
    Envelope,
    ErrorItem,
    Review,
)
from amber.core.contract.registries import ErrorCode
from amber.core.contract.tasks.reviewer import (
    CheckConsistencyTask,
    ComparedValue,
    Tolerance,
)
from amber.core.specialist import (
    BaseSpecialist,
    CorePlan,
    Phase,
    RulePack,
    RunContext,
    ToolEntry,
    register_specialist,
)
from amber.specialists.reviewer import ids
from amber.specialists.reviewer.confidence import confidence_for
from amber.specialists.reviewer.config import ReviewerConfig
from amber.specialists.reviewer.consistency.extractors import pair_row
from amber.specialists.reviewer.consistency.registry import ConsistencyRow
from amber.specialists.reviewer.domain.compare import compare_pair
from amber.specialists.reviewer.domain.severity import max_severity, severity_for
from amber.specialists.reviewer.findings import (
    GATE_CALC,
    RC13_CALC,
    FindingFactory,
    code_evidence,
    pair_params,
    register_reviewer_calcs,
)
from amber.specialists.reviewer.models import Extracted, PairResult, RunState, TargetView
from amber.specialists.reviewer.open_items import open_item
from amber.specialists.reviewer.reader import ReviewerFindingReader
from amber.specialists.reviewer.rules import RULEPACK, gates
from amber.specialists.reviewer.rules.consistency import FieldOutcome, code_compare

__all__ = ["DESC_CONSISTENCY", "ReviewerSchemaInvalid", "ReviewerSpecialist"]

register_reviewer_calcs()

DESC_CONSISTENCY = (
    "Use when two or more findings from different specialists state the same fact (a company "
    "name, a screen result, a lead time, a need-by date, a clock start) and you need to know "
    "whether they agree. Not for checking one finding against its source, and not for comparing "
    "two bidders. Flags only. Never decides, rewrites or approves."
)

_CONSISTENCY_TYPES = (
    "cross_specialist_inconsistency",
    "no_challenge_raised",
    "review_inconclusive",
    "missing_evidence",
    "instruction_text_quoted",
)


class ReviewerSchemaInvalid(ValueError):
    """A task the registry or the RC-9 vocabulary refuses; mapped to SCHEMA_INVALID."""

    code = ErrorCode.SCHEMA_INVALID
    retryable = False

    def __init__(self, message: str, *, field: str) -> None:
        super().__init__(message)
        self.field = field


@register_specialist
class ReviewerSpecialist(BaseSpecialist):
    id: ClassVar[SpecialistId] = "reviewer_challenger"
    version: ClassVar[str] = "0.1.0"
    tools: ClassVar[Mapping[str, ToolEntry]] = {
        ids.CHECK_CONSISTENCY: ToolEntry(
            CheckConsistencyTask, _CONSISTENCY_TYPES, "small", DESC_CONSISTENCY
        ),
    }

    def pipeline(self, tool: str) -> PipelineSpec:
        """Code-only: every outcome is decided in `pre_core`; no unit runs a step."""
        return PipelineSpec()

    def rules(self) -> RulePack:
        return RULEPACK

    def pre_validate(self, raw_task: dict[str, Any], ctx: RunContext) -> Envelope | None:
        key = gates.reject_action(raw_task)
        if key is not None:
            raise ReviewerSchemaInvalid(
                f"RC-9: the reviewer flags only; it never acts on {key!r}", field=f"/task/{key}"
            )
        return None

    def plan_core(self, ctx: RunContext) -> CorePlan:
        """One review phase with no units: code-lane items have no unit (§P.3.5)."""
        review = Phase(
            name="review",
            toolset_phase="review",
            prompt_ids=[],
            budget_share=Decimal(1),
            per_unit=True,
        )
        return CorePlan(phases=[review], units=[])

    async def pre_core(self, tool: str, task: StrictModel, ctx: RunContext) -> RunState:
        assert isinstance(task, CheckConsistencyTask)
        cfg = ReviewerConfig.from_views(ctx.rulepack)
        state = RunState(config_deps=cfg.config_deps())
        self._check_task(task, cfg)
        if ctx.access.price_view:
            state.checks_run.append(
                _check(ids.RC_ACCESS, "pass", "run", "price_view forced false (no bid pairwise)")
            )
        reader = ReviewerFindingReader(ctx.findings, cfg.read_fields)
        for i, finding_id in enumerate(task.finding_ids):
            view = reader.get(finding_id)
            if view is None:
                state.errors.append(
                    ErrorItem(
                        code=ErrorCode.SCOPE_VIOLATION,
                        message=f"finding {finding_id} is not readable in this run's scopes",
                        field=f"/task/finding_ids/{i}",
                        retryable=False,
                    )
                )
                continue
            if gates.is_reviewer_finding(view):
                raise ReviewerSchemaInvalid(
                    "a reviewer finding is never a target", field=f"/task/finding_ids/{i}"
                )
            state.views[finding_id] = view
        if state.views and not gates.needs_two_specialists(list(state.views.values())):
            raise ReviewerSchemaInvalid(
                "check_consistency needs findings from at least two specialists",
                field="/task/finding_ids",
            )
        state.checks_run.append(
            _check(
                "RC-1/RC-16",
                "skipped",
                "run",
                "evidence version and verification not readable through ctx.findings; "
                "checked: evidence ids and freshness",
            )
        )
        factory = FindingFactory()
        rubric_version = task.rubric_version or str(cfg.settings["rubric.current"])
        valid = [
            v
            for v in state.views.values()
            if self._gate(v, state, factory, rubric_version, cfg.severity_map)
        ]
        for row in cfg.registry.rows:
            if task.fields is not None and row.field_key not in task.fields:
                continue
            if task.subject.kind not in row.subject_kinds:
                state.checks_run.append(_check(row.key, "skipped", row.key, "subject kind"))
                continue
            self._compare_row(row, task, cfg, valid, state, factory, rubric_version)
        return state

    async def post_core(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> CoreOutcome:
        state = outcome.data
        assert isinstance(state, RunState)
        outcome.findings.extend(state.findings)
        outcome.evidence.update(state.evidence)
        outcome.open_items.extend(state.open_items)
        outcome.checks_run.extend(state.checks_run)
        outcome.errors.extend(state.errors)
        return outcome

    def assemble(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> Envelope:
        state = outcome.data
        assert isinstance(state, RunState)
        flagged = [f for f in outcome.findings if f.type == "cross_specialist_inconsistency"]
        unsettled = [i for i in outcome.open_items if i.reason_code == "REVIEW_CHALLENGE"]
        outcome.summary = (
            f"{len(state.views)} findings compared. {len(flagged)} flagged. "
            f"{len(unsettled)} left for a person. Nothing was changed."
        )
        env = self._envelope(ctx, outcome)
        assert not env.handoff_requests, "the reviewer is a leaf"
        targets = [
            DependsOn(ref_id=v.finding_id, kind="finding", version=None, content_hash=v.output_hash)
            for v in state.views.values()
        ]
        needs_review = any(f.severity != "info" for f in outcome.findings) or bool(
            outcome.open_items
        )
        review = Review(
            status="REQUIRED" if needs_review else "NOT_REQUIRED",
            reviewer_role=ids.PROCUREMENT_MANAGER if needs_review else None,
            reason_codes=sorted(state.fired),
        )
        return env.model_copy(
            update={
                "depends_on": [*env.depends_on, *targets, *state.config_deps],
                "review": review,
            }
        )

    # --- steps --------------------------------------------------------------------------------

    @staticmethod
    def _check_task(task: CheckConsistencyTask, cfg: ReviewerConfig) -> None:
        known = cfg.registry.field_keys
        for i, key in enumerate(task.fields or []):
            if key not in known:
                raise ReviewerSchemaInvalid(
                    f"unknown registry field {key!r}", field=f"/task/fields/{i}"
                )
        for key in task.tolerances or {}:
            if key not in known:
                raise ReviewerSchemaInvalid(
                    f"unknown registry field {key!r}", field=f"/task/tolerances/{key}"
                )
        current = str(cfg.settings["rubric.current"])
        if task.rubric_version not in (None, current):
            raise ReviewerSchemaInvalid(
                f"rubric {task.rubric_version!r} is not the installed {current!r}",
                field="/task/rubric_version",
            )

    @staticmethod
    def _gate(
        v: TargetView,
        state: RunState,
        factory: FindingFactory,
        rubric_version: str,
        smap: Mapping[str, Mapping[Severity, Severity]],
    ) -> bool:
        """RC-16 then RC-1: a refused target gets its one outcome finding and no comparison."""
        base: dict[str, Any] = {
            "check_kind": "consistency",
            "rubric_version": rubric_version,
            "target_specialist": v.specialist_id,
            "target_type": v.type,
            "target_subject_key": v.subject_key,
            "target_output_hash": v.output_hash,
        }
        role = v.reviewer_role or ids.PROCUREMENT_MANAGER
        stale = gates.check_target(v)
        if stale is not None:
            params = {"rule_id": ids.RC_16, "freshness": v.freshness, "target": v.finding_id}
            ev = code_evidence(GATE_CALC, params, stale, quote=f"RC-16 {v.finding_id}: {stale}")
            state.evidence[ev.evidence_id] = ev
            finding = factory.build(
                "review_inconclusive",
                {**base, "reason": stale},
                statement=f"Finding {v.finding_id} is {v.freshness}; it was not compared.",
                severity=severity_for("review_inconclusive", v.severity, smap),
                confidence=confidence_for("code", rule_id=ids.RC_16),
                evidence_ids=[ev.evidence_id],
                target_finding_ids=[v.finding_id],
                reviewer_role=role,
            )
            state.findings.append(finding)
            state.errors.append(
                ErrorItem(
                    code=ErrorCode.STALE_INPUT,
                    message=f"finding {v.finding_id} is {v.freshness}",
                    retryable=True,
                )
            )
            state.open_items.append(
                open_item(
                    "DOCUMENT_STALE",
                    key=v.finding_id,
                    needed=f"A fresh run of the producer of {v.finding_id}.",
                    question="Re-run the producer so the finding can be compared?",
                    finding_ids=[finding.finding_id, v.finding_id],
                    blocking=False,
                    owner_role=role,
                )
            )
            state.fired.add(ids.RC_16)
            return False
        missing = gates.check_evidence(v)
        if missing is not None:
            params = {
                "rule_id": ids.RC_1,
                "evidence_ids": len(v.evidence_ids),
                "target": v.finding_id,
            }
            ev = code_evidence(GATE_CALC, params, missing, quote=f"RC-1 {v.finding_id}: {missing}")
            state.evidence[ev.evidence_id] = ev
            finding = factory.build(
                "missing_evidence",
                {**base, "reason": missing, "target_finding_id": v.finding_id},
                statement=f"Finding {v.finding_id} cites no evidence; it was not compared.",
                severity=severity_for("missing_evidence", v.severity, smap),
                confidence=confidence_for("code", rule_id=ids.RC_1),
                evidence_ids=[ev.evidence_id],
                target_finding_ids=[v.finding_id],
                reviewer_role=role,
            )
            state.findings.append(finding)
            state.open_items.append(
                open_item(
                    "EVIDENCE_INSUFFICIENT",
                    key=v.finding_id,
                    needed=f"Cited evidence for {v.finding_id}.",
                    question="Can the producer cite the source of this finding?",
                    finding_ids=[finding.finding_id, v.finding_id],
                    blocking=False,
                    owner_role=role,
                )
            )
            state.fired.add(ids.RC_1)
            return False
        return True

    def _compare_row(
        self,
        row: ConsistencyRow,
        task: CheckConsistencyTask,
        cfg: ReviewerConfig,
        views: list[TargetView],
        state: RunState,
        factory: FindingFactory,
        rubric_version: str,
    ) -> None:
        plan = pair_row(row, views, cfg.settings)
        for skip in plan.skips:
            state.checks_run.append(_check(ids.RC_13, "skipped", row.key, skip))
        if not plan.pairs:
            return
        tol = self._tolerance(row, task, cfg)
        results = [
            compare_pair(row, a.extracted, b.extracted, tol, name_bands=cfg.name_bands)
            for a, b in plan.pairs
        ]
        outcome = code_compare(row, results)
        involved = {r.view.finding_id: r.view for pair in plan.pairs for r in pair}
        if outcome.finding_type is None:
            self._unsettled(row, outcome, involved, state)
            return
        self._code_finding(row, task, cfg, outcome, tol, involved, state, factory, rubric_version)

    @staticmethod
    def _tolerance(
        row: ConsistencyRow, task: CheckConsistencyTask, cfg: ReviewerConfig
    ) -> Tolerance | None:
        given = (task.tolerances or {}).get(row.field_key)
        if given is not None:
            return given
        if row.normaliser == "days":
            return Tolerance(abs=cfg.decimal("consistency.tolerance.days_abs"), unit=row.unit)
        return None

    def _unsettled(
        self,
        row: ConsistencyRow,
        outcome: FieldOutcome,
        involved: Mapping[str, TargetView],
        state: RunState,
    ) -> None:
        """`needs_interpretation`: R-CC-1 is a model unit, which this build does not run."""
        reasons = sorted({p.reason for p in outcome.pairs if p.code_result != "equal"})
        basis = sorted({b for p in outcome.pairs for b in p.basis_differs})
        if basis:
            reasons.append("basis: " + ", ".join(basis))
        state.checks_run.append(
            _check(
                "R-CC-1",
                "skipped",
                row.key,
                f"needs interpretation ({', '.join(reasons)}); no model unit in this build",
            )
        )
        state.open_items.append(
            open_item(
                "REVIEW_CHALLENGE",
                key=row.key,
                needed=f"A person to compare {row.field_key} across {len(involved)} findings.",
                question=(
                    f"Not reviewed by the model: do these findings agree on {row.field_key}? "
                    "Check each against its evidence."
                ),
                finding_ids=list(involved),
                blocking=True,
                owner_role=ids.PROCUREMENT_MANAGER,
            )
        )
        state.fired.add(ids.RC_13)

    def _code_finding(
        self,
        row: ConsistencyRow,
        task: CheckConsistencyTask,
        cfg: ReviewerConfig,
        outcome: FieldOutcome,
        tol: Tolerance | None,
        involved: Mapping[str, TargetView],
        state: RunState,
        factory: FindingFactory,
        rubric_version: str,
    ) -> None:
        assert outcome.finding_type is not None
        evidence_ids: list[str] = []
        for pair in outcome.pairs:
            a, b = pair.compared
            ev = code_evidence(
                RC13_CALC,
                pair_params(row, a, b, tol, cfg.name_bands),
                pair.code_result,
                quote=f"{row.row_id} {row.field_key}: {a.finding_id} vs {b.finding_id}: "
                f"{pair.code_result}",
            )
            state.evidence[ev.evidence_id] = ev
            evidence_ids.append(ev.evidence_id)
        mismatch = outcome.code_result == "mismatch"
        payload: dict[str, Any] = {
            "check_kind": "consistency",
            "rubric_version": rubric_version,
            "target_specialist": None,
            "target_type": None,
            "target_subject_key": None,
            "target_output_hash": None,
            "suggested_action": "human_decide" if mismatch else None,
            "field_key": row.field_key,
            "row_id": row.row_id,
            "subject_kind": task.subject.kind,
            "subject_ref_id": task.subject.ref_id,
            "compared": [c.model_dump(mode="json") for c in _compared(outcome.pairs)],
            "lane": "code",
            "code_result": outcome.code_result,
            "basis_differs": sorted({b for p in outcome.pairs for b in p.basis_differs}),
            "tolerance_used": outcome.pairs[0].tolerance_used,
            "verdict": "inconsistent" if mismatch else "supported",
        }
        target_severity: Severity = max_severity(v.severity for v in involved.values())
        severity = severity_for(outcome.finding_type, target_severity, cfg.severity_map)
        statement = (
            f"{row.field_key} differs between {len(involved)} findings (registry {row.row_id})."
            if mismatch
            else f"{row.field_key} agrees across {len(involved)} findings (registry {row.row_id})."
        )
        finding = factory.build(
            outcome.finding_type,
            payload,
            statement=statement,
            severity=severity,
            confidence=confidence_for("code", rule_id=ids.RC_13, match=True),
            evidence_ids=evidence_ids,
            target_finding_ids=list(involved),
            reviewer_role=ids.PROCUREMENT_MANAGER,
        )
        state.findings.append(finding)
        state.checks_run.append(_check(ids.RC_13, "pass", row.key, outcome.code_result))
        if mismatch:
            state.fired.update({ids.RC_13, ids.RC_3})
            state.open_items.append(
                open_item(
                    "VALUE_CONFLICT",
                    key=row.key,
                    needed=f"A ruling on which {row.field_key} holds.",
                    question=f"The findings state different {row.field_key} values. Which holds?",
                    finding_ids=[finding.finding_id, *involved],
                    blocking=severity == "blocking",
                    owner_role=ids.PROCUREMENT_MANAGER,
                )
            )


def _compared(pairs: tuple[PairResult, ...]) -> list[ComparedValue]:
    seen: dict[str, Extracted] = {}
    for pair in pairs:
        for side in pair.compared:
            seen.setdefault(side.finding_id, side)
    return [
        ComparedValue(
            finding_id=x.finding_id,
            field=x.field,
            value=x.values[0] if len(x.values) == 1 else x.values,
            unit=x.unit,
            basis={k: v[0] if len(v) == 1 else v for k, v in x.basis.items()},
        )
        for x in seen.values()
    ]


def _check(check_id: str, result: Any, location: str, message: str) -> CheckRun:
    return CheckRun(check_id=check_id, result=result, location=location, message=message)
