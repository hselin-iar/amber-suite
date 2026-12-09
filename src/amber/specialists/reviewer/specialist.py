"""`ReviewerSpecialist` (DOC3-reviewer_challenger §P.3.5). Orchestrates only: values come from
`domain/`, `consistency/`, `rules/`, `findings.py`, `outcomes.py`, `confidence.py` and `status.py`.

`pre_core` runs the code lane (RC-9, RC-16, RC-1, RC-12, RC-4, the RC-13 registry compare) with no
model call and turns everything code cannot decide into `ReviewItem`s; `plan_core` gives one
`CoreUnit` per item (`unit_id = item_id`, a child budget of `budget.tools_per_trial` tool calls);
each unit runs the six item-scoped tools (`tools.py`), agentic (the `AgentLoop`, pass 1 only) or
pipeline (`pipeline.py`); `post_core` maps the submitted statement answers to findings
(`outcomes.py`), runs the RC-17 second trial (`trials.py`) and RC-19/RC-20.

RC-18: a unit whose model is unavailable ends alone (`isolate_model_unavailable`) and its item goes
to a person; a private profile (`location_policy == "LOCAL_ONLY"`) gets the private budgets of
§P.3.5 pre_core step 7 (tool calls per trial, page window, span budget per trial).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from decimal import Decimal
from typing import Any, ClassVar, Literal

from sqlalchemy.exc import SQLAlchemyError

from amber.core.agent import (
    AgentSpec,
    Budget,
    CoreOutcome,
    PipelineSpec,
    UnitResult,
    prompt_version,
    register_agent_spec,
)
from amber.core.contract.base import Severity, SpecialistId, StrictModel
from amber.core.contract.envelope import (
    CheckRun,
    DependsOn,
    Envelope,
    ErrorItem,
    Review,
)
from amber.core.contract.evidence import Evidence
from amber.core.contract.finding import Finding
from amber.core.contract.ids import digest26
from amber.core.contract.registries import ErrorCode, RoleAlias
from amber.core.contract.tasks.reviewer import (
    ChallengePairwiseTask,
    CheckConsistencyTask,
    CheckKind,
    ComparedValue,
    PairSide,
    ReviewCheckKind,
    ReviewFindingsTask,
    ReviewFindingType,
    Tolerance,
)
from amber.core.llm import LlmError, ModelUnavailable
from amber.core.specialist import (
    BaseSpecialist,
    CorePlan,
    CoreUnit,
    FindingEvidenceReader,
    Phase,
    RulePack,
    RunContext,
    ToolEntry,
    register_specialist,
)
from amber.core.store import ScopeGuard, ScopeViolation, Store
from amber.core.tools import ToolSet
from amber.specialists.reviewer import ids, prompts
from amber.specialists.reviewer.asking import fixed_prompt_chars, prompt_id_for
from amber.specialists.reviewer.checker import check_claims
from amber.specialists.reviewer.confidence import confidence_for
from amber.specialists.reviewer.config import (
    CONFIG_ROOT,
    RULEPACK_PATH,
    ReviewerConfig,
    load_rulepack_settings,
)
from amber.specialists.reviewer.consistency.extractors import pair_row
from amber.specialists.reviewer.consistency.registry import ConsistencyRow
from amber.specialists.reviewer.domain.atomize import atomize_claim
from amber.specialists.reviewer.domain.cache_key import review_cache_key
from amber.specialists.reviewer.domain.check_kinds import applicable, derive_check_kinds
from amber.specialists.reviewer.domain.compare import compare_pair
from amber.specialists.reviewer.domain.heterogeneity import label
from amber.specialists.reviewer.domain.severity import max_severity, severity_for
from amber.specialists.reviewer.domain.spans import build_spans, span_budget
from amber.specialists.reviewer.findings import (
    GATE_CALC,
    RC13_CALC,
    FindingFactory,
    code_evidence,
    pair_params,
    register_reviewer_calcs,
)
from amber.specialists.reviewer.models import (
    Extracted,
    ItemSession,
    PairResult,
    ReviewItem,
    ReviewLinkRow,
    RunState,
    Span,
    TargetView,
)
from amber.specialists.reviewer.open_items import open_item
from amber.specialists.reviewer.outcomes import (
    build_model_outcomes,
    memo_sha,
    owner_role,
    record_outcome,
)
from amber.specialists.reviewer.pipeline import PIPELINES, pipeline_tool_count
from amber.specialists.reviewer.reader import ReviewerFindingReader
from amber.specialists.reviewer.repo import CachedReview, ReviewerRepo
from amber.specialists.reviewer.rules import RULEPACK, abstain, gates, second_signal
from amber.specialists.reviewer.rules.consistency import FieldOutcome, code_compare
from amber.specialists.reviewer.rules.injection import scan
from amber.specialists.reviewer.tools import build_toolset
from amber.specialists.reviewer.trials import second_trial

__all__ = [
    "DESC_CONSISTENCY",
    "DESC_PAIRWISE",
    "DESC_REVIEW",
    "ReviewerSchemaInvalid",
    "ReviewerSpecialist",
    "parallel_units",
]

register_reviewer_calcs()
register_agent_spec(
    "reviewer_challenger",
    AgentSpec(
        role=RoleAlias.REVIEWER,
        prompts=prompts.SYSTEM_PROMPTS,
        claim_model=None,  # pass 1 only: `submit_verdict` is the terminal call (§P.3.7)
    ),
    phase=ids.REVIEW_PHASE,
)

DESC_REVIEW = (
    "Use to challenge the meaning of one to forty verified findings from one or more "
    "specialists: source support, equivalence, assumption, scope creep, memo lines. Called by "
    "the coordinator on triggers, or directly for a flagged finding. Not for extracting, "
    "recomputing or fixing anything, and not on findings that failed V1-V4. Flags only. Never "
    "decides, rewrites or approves."
)
DESC_CONSISTENCY = (
    "Use when two or more findings from different specialists state the same fact (a company "
    "name, a screen result, a lead time, a need-by date, a clock start) and you need to know "
    "whether they agree. Not for checking one finding against its source, and not for comparing "
    "two bidders. Flags only. Never decides, rewrites or approves."
)
DESC_PAIRWISE = (
    "Use to re-run a comparative judgment (A vs B: two bid lines, two products, two vendors' "
    "insurance wording) in both orders and report flips. Not for single-claim support (use "
    "review_findings). Flags only. Never decides, rewrites or approves."
)

_REVIEW_TYPES = (
    "source_mismatch",
    "partial_support",
    "polarity_mismatch",
    "equivalence_unsupported",
    "unsupported_assumption",
    "scope_creep",
    "memo_status_mismatch",
    "missing_evidence",
    "review_inconclusive",
    "reviewer_disagreement",
    "no_challenge_raised",
    "spot_check_selected",
    "instruction_text_quoted",
)
_CONSISTENCY_TYPES = (
    "cross_specialist_inconsistency",
    "no_challenge_raised",
    "review_inconclusive",
    "missing_evidence",
    "instruction_text_quoted",
)
_PAIRWISE_TYPES = (
    "pairwise_order_flip",
    "equivalence_unsupported",
    "source_mismatch",
    "no_challenge_raised",
    "review_inconclusive",
    "missing_evidence",
    "instruction_text_quoted",
)


def parallel_units(settings: Mapping[str, Any]) -> int | None:
    """Rule pack `parallel.units`, or None (the core default: the profile's limit alone)."""
    value = settings.get("parallel.units")
    return None if value is None else int(value)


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
        ids.REVIEW_FINDINGS: ToolEntry(ReviewFindingsTask, _REVIEW_TYPES, "medium", DESC_REVIEW),
        ids.CHECK_CONSISTENCY: ToolEntry(
            CheckConsistencyTask, _CONSISTENCY_TYPES, "small", DESC_CONSISTENCY
        ),
        ids.CHALLENGE_PAIRWISE: ToolEntry(
            ChallengePairwiseTask, _PAIRWISE_TYPES, "small", DESC_PAIRWISE
        ),
    }

    max_parallel_units: ClassVar[int | None] = parallel_units(
        load_rulepack_settings(CONFIG_ROOT / RULEPACK_PATH)[1]
    )
    """Rule pack `parallel.units`, read from disk at import (a ClassVar cannot follow a run's
    `ctx.rulepack`); the scheduler takes min(it, `profile.max_parallel_units`)."""
    isolate_model_unavailable: ClassVar[bool] = True
    """RC-18: a unit's MODEL_UNAVAILABLE ends only that unit; `post_core` sends its item to a
    person and the other items are still released."""

    def __init__(self) -> None:
        self._runs: dict[str, RunState] = {}
        """Run state by run id: the locked `plan_core(ctx)` and `toolset(ctx)` get no state."""

    def pipeline(self, tool: str) -> PipelineSpec:
        return PIPELINES[tool]

    def rules(self) -> RulePack:
        return RULEPACK

    def toolset(self, ctx: RunContext) -> ToolSet:
        """The item's six tools; a unit is found by its own budget handle (`unit.sub_budget`)."""
        state = self._runs.get(ctx.run_id)
        item_id = None if state is None else state.unit_of_budget.get(id(ctx.budget))
        if state is None or item_id is None or state.rubric is None:
            return ToolSet.empty()
        return build_toolset(state.sessions[item_id], state.rubric)

    def pre_validate(self, raw_task: dict[str, Any], ctx: RunContext) -> Envelope | None:
        key = gates.reject_action(raw_task)
        if key is not None:
            raise ReviewerSchemaInvalid(
                f"RC-9: the reviewer flags only; it never acts on {key!r}", field=f"/task/{key}"
            )
        return None

    async def pre_core(self, tool: str, task: StrictModel, ctx: RunContext) -> RunState:
        cfg = ReviewerConfig.from_views(ctx.rulepack)
        current = str(cfg.settings["rubric.current"])
        asked = getattr(task, "rubric_version", None)
        if asked not in (None, current):
            raise ReviewerSchemaInvalid(
                f"rubric {asked!r} is not the installed {current!r}", field="/task/rubric_version"
            )
        state = RunState(
            config_deps=cfg.config_deps(), tool=tool, rubric=cfg.rubric, rubric_version=current
        )
        self._runs[ctx.run_id] = state
        if ctx.access.price_view:
            state.checks_run.append(
                _check(ids.RC_ACCESS, "pass", "run", "price_view forced false (Q-10 default no)")
            )
        # §P.3.5 step 1 / §P.5: Q-10 is undecided (default no), so every read is price_view false.
        narrowed = replace(ctx, access=ctx.access.model_copy(update={"price_view": False}))
        reader = ReviewerFindingReader(narrowed.findings, cfg.read_fields, access=narrowed.access)
        factory = FindingFactory()
        if isinstance(task, CheckConsistencyTask):
            self._pre_consistency(task, cfg, reader, ctx, state, factory)
        elif isinstance(task, ReviewFindingsTask):
            self._pre_review(task, cfg, reader, ctx, state, factory)
        else:
            assert isinstance(task, ChallengePairwiseTask)
            self._pre_pairwise(task, cfg, reader, ctx, state, factory)
        state.factory = factory
        if state.items and ctx.profile.flags.get("reviewer.enabled", True) is False:
            # A2: the coordinator sent these targets to a person; only the code lane runs
            for key in sorted(state.items):
                state.checks_run.append(
                    _check(
                        ids.A2_DISABLED,
                        "skipped",
                        key,
                        "reviewer.enabled is false: no model review (the target went to a person)",
                    )
                )
            state.items.clear()
        state.round_no = int(getattr(task, "round_no", 1))
        state.parent_correlation_id = getattr(task, "parent_correlation_id", None)
        if state.items:
            state.heterogeneity = self._heterogeneity(task, ctx, state)
            if isinstance(task, ReviewFindingsTask):
                self._cache_lookup(cfg, ctx, state)
        return state

    def plan_core(self, ctx: RunContext) -> CorePlan:
        """One per-unit review phase; one unit per model item (§P.3.5). Code-lane items have no
        unit, and an empty unit list is legal (the shell goes straight to `post_core`)."""
        state = self._runs.get(ctx.run_id)
        items = [] if state is None else [state.items[k] for k in sorted(state.items)]
        local = bool(items) and ctx.llm.runtime(RoleAlias.REVIEWER).location == "LOCAL"
        prompt_ids = sorted({prompt_id_for(i.check_kind, local=local) for i in items})
        review = Phase(
            name=ids.REVIEW_PHASE,
            toolset_phase=ids.REVIEW_PHASE,
            prompt_ids=prompt_ids,
            budget_share=Decimal(1),
            per_unit=True,
        )
        if state is None or not items:
            return CorePlan(phases=[review], units=[])
        cfg = ReviewerConfig.from_views(ctx.rulepack)
        private = _private(ctx)
        # private: <=3 tool calls per trial for the model's own loop. The pipeline's fixed steps
        # (get_finding, read_page per page, quote_span per span, submit_verdict) need at least 4
        # for one cited span, so pipeline mode keeps `budget.tools_per_trial`.
        private_loop = private and ctx.mode == "agentic"
        per_trial = int(
            cfg.settings[
                "budget.tools_per_trial_private" if private_loop else "budget.tools_per_trial"
            ]
        )
        # RC-17: a single item may need a second trial; it costs one tool call (`trials.py`)
        second = max(0, int(cfg.settings["trials.negative"]) - 1)
        caps = ctx.budget.caps
        n = len(items)
        units: list[CoreUnit] = []
        if private:
            items = [self._private_spans(item, cfg, ctx, state, local=local) for item in items]
            state.checks_run.append(
                _check(
                    ids.PRIVATE_BUDGET,
                    "pass",
                    "run",
                    f"private profile: {per_trial} tool call(s) per trial per target; "
                    f"page window {cfg.settings['page_window.private']} unless one page is cited",
                )
            )
        for item in items:
            # `budget.tools_per_trial` is per finding the item reads: a consistency pair or a
            # pairwise comparison reads two or three findings in the same trial (§P.3.8)
            first = per_trial * len(item.targets)
            if ctx.mode == "pipeline":
                first = max(first, pipeline_tool_count(ItemSession(item=item)))
            wanted = 0 if item.check_kind == "pairwise" else second
            trial_cap = max(1, min(first, caps.tools))
            # trial 1 (AgentLoop or pipeline) is capped at its own allowance; the reserved calls
            # are spent only by `second_trial` (`_second_trials`), within the run's tool cap
            reserve = max(0, min(first + wanted, caps.tools) - trial_cap)
            if wanted and reserve < wanted:
                state.checks_run.append(
                    _check(
                        ids.RC_17,
                        "skipped",
                        item.item_id,
                        f"{reserve} of {wanted} second-trial tool call(s) reserved: the unit cap "
                        f"{first + wanted} is clamped to the run's {caps.tools}",
                    )
                )
            sub = ctx.budget.child(
                Budget(
                    tools=trial_cap,
                    tokens=max(1, caps.tokens // n),
                    cost=None if caps.cost is None else caps.cost / n,
                    wall_ms=caps.wall_ms,
                )
            )
            state.unit_of_budget[id(sub)] = item.item_id
            state.budget_of_unit[item.item_id] = sub
            state.reserve_of_unit[item.item_id] = reserve
            state.sessions[item.item_id] = ItemSession(item=item)
            units.append(CoreUnit(unit_id=item.item_id, scope_ids=item.scope_ids, sub_budget=sub))
        return CorePlan(phases=[review], units=units)

    async def post_core(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> CoreOutcome:
        state = outcome.data
        assert isinstance(state, RunState)
        if state.sessions:
            cfg = ReviewerConfig.from_views(ctx.rulepack)
            self._unavailable_units(outcome, state)
            self._terminal_submit(outcome, state, ctx)
            partial = frozenset(u.unit_id for u in outcome.units if u.status == "partial")
            await self._second_trials(outcome, state, cfg, ctx, partial)
            await self._second_signals(state, cfg, ctx, partial)
            partial = frozenset(u.unit_id for u in outcome.units if u.status == "partial")
            assert state.factory is not None
            result = build_model_outcomes(state, cfg, state.factory, partial_units=partial)
            state.reviewed += result.reviewed
            await self._save_links(result.by_item, state, ctx)
            refused = sum(s.refusals for s in state.sessions.values())
            if refused:
                state.checks_run.append(
                    _check("ITEM_SCOPE", "fail", "run", f"{refused} tool call(s) refused")
                )
        outcome.findings.extend(state.findings)
        outcome.evidence.update(state.evidence)
        outcome.open_items.extend(state.open_items)
        outcome.checks_run.extend(state.checks_run)
        outcome.errors.extend(
            e
            for e in state.errors
            if e.code != ErrorCode.MODEL_UNAVAILABLE or e not in outcome.errors
        )
        return outcome

    async def _second_trials(
        self,
        outcome: CoreOutcome,
        state: RunState,
        cfg: ReviewerConfig,
        ctx: RunContext,
        partial: frozenset[str],
    ) -> None:
        """RC-17 (§P.3.5): one code-driven second trial for a negative first verdict or a
        blocking target, charged to the item's own budget; never a third (E20)."""
        trials_negative = int(cfg.settings["trials.negative"])
        for item_id in sorted(state.sessions):
            session = state.sessions[item_id]
            item, sub = session.item, session.submitted
            if item.check_kind == "pairwise" or sub is None or item_id in partial:
                continue
            first = gates.model_abstain_reason(
                submitted=True,
                verdict=sub.verdict,
                minted=len(sub.evidence_ids),
                budget_cut=False,
                format_failed=item_id in state.format_failed,
            )
            blocking = any(t.severity == "blocking" for t in item.targets)
            if first is not None or not abstain.needs_second_trial(
                sub.verdict, target_blocking=blocking, trials_negative=trials_negative
            ):
                continue
            session.second_wanted = True
            # the reserved tool call(s), with what is left of the unit's tokens, cost and time
            unit_budget = state.budget_of_unit[item_id]
            reserve = state.reserve_of_unit.get(item_id, 0)
            left = unit_budget.remaining()
            if (
                reserve < 1
                or ctx.budget.exhausted
                or left.tokens < 1
                or left.wall_ms < 1
                or (left.cost is not None and left.cost <= 0)
            ):
                session.second_cut = True
                for k, unit in enumerate(outcome.units):
                    if unit.unit_id == item_id:
                        outcome.units[k] = UnitResult(
                            unit.unit_id, unit.phase, "partial", ("second_trial",)
                        )
                continue
            assert state.rubric is not None
            budget = ctx.budget.child(
                Budget(tools=reserve, tokens=left.tokens, cost=left.cost, wall_ms=left.wall_ms)
            )
            unit_ctx = replace(ctx, budget=budget, scope_ids=item.scope_ids)
            try:
                trial = await second_trial(session, state.rubric, unit_ctx)
            except ModelUnavailable as exc:
                # RC-18: the first answer is not released as decided; the run goes on
                session.second_unavailable = True
                _model_unavailable(state, item_id, _unavailable_error(exc), "second trial")
                continue
            session.second_verdict = trial.verdict
            session.second_answers = {str(k): str(v) for k, v in trial.answers.items()}
            state.checks_run.append(
                _check(
                    ids.RC_17,
                    "pass" if trial.verdict == sub.verdict else "fail",
                    item_id,
                    f"second trial: {sub.verdict} then {trial.verdict or 'no answer'}",
                )
            )

    async def _second_signals(
        self, state: RunState, cfg: ReviewerConfig, ctx: RunContext, partial: frozenset[str]
    ) -> None:
        """RC-19/RC-20 (§P.3.5 step 4): only for `source_support` and only when
        `second_signal.enabled`; the checker never decides, it routes a disagreement to a person."""
        if not bool(cfg.settings["second_signal.enabled"]):
            return
        limit = cfg.settings["second_signal.max_span_tokens"]
        max_sentences = int(cfg.settings["second_signal.max_sentences"])
        max_calls = int(cfg.settings["checker_max_calls_per_target"])
        for item_id in sorted(state.sessions):
            session = state.sessions[item_id]
            item, sub = session.item, session.submitted
            if item.check_kind != "source_support" or sub is None or item_id in partial:
                continue
            target = item.targets[0]
            quotes = [
                session.minted[e].quote or "" for e in sub.evidence_ids if e in session.minted
            ]
            evidence_text = "\n".join(q for q in quotes if q)
            sentences = atomize_claim(target, cfg.atomize_templates, max_sentences=max_sentences)
            table_only = bool(target.evidence) and all(
                e.locator is not None and e.locator.table_id for e in target.evidence
            )
            skip = second_signal.skip_reason(
                sentences,
                table_only=table_only,
                span_tokens=len(evidence_text.split()),
                max_span_tokens=None if limit is None else int(limit),
            )
            if skip is None and not evidence_text:
                skip = "no_own_quote"
            if skip is not None:
                session.signal_skip = skip
                state.checks_run.append(
                    _check(ids.RC_20, "skipped", item_id, f"second signal n/a: {skip}")
                )
                continue
            assert sentences is not None
            unit_ctx = replace(ctx, scope_ids=item.scope_ids)
            run = await check_claims(sentences, evidence_text, unit_ctx, max_calls=max_calls)
            session.signal = run
            if run.error is not None:
                state.errors.append(run.error)
            if run.label == "n/a":
                state.checks_run.append(
                    _check(ids.RC_20, "skipped", item_id, f"second signal n/a: {run.reason}")
                )

    @staticmethod
    def _unavailable_units(outcome: CoreOutcome, state: RunState) -> None:
        """RC-18 (§P.3.4): a unit that ended on MODEL_UNAVAILABLE (after the gateway's retry)
        leaves its item undecided; `outcomes.py` gives it `review_inconclusive(model_unavailable)`
        and a REVIEW_CHALLENGE. A unit that had already submitted (the failure came on the
        AgentLoop's turn after the terminal `submit_verdict`) keeps its answer."""
        for k, unit in enumerate(outcome.units):
            session = state.sessions.get(unit.unit_id)
            if unit.status != "unavailable" or session is None:
                continue
            if session.submitted is not None:
                outcome.units[k] = UnitResult(unit.unit_id, unit.phase, "complete")
                state.checks_run.append(
                    _check(
                        ids.RC_18,
                        "skipped",
                        unit.unit_id,
                        "outage after submit_verdict; answer kept",
                    )
                )
                continue
            session.unavailable = True
            # the shell already put the unit's MODEL_UNAVAILABLE in `outcome.errors`
            _model_unavailable(state, unit.unit_id, None, "unit")

    def _private_spans(
        self,
        item: ReviewItem,
        cfg: ReviewerConfig,
        ctx: RunContext,
        state: RunState,
        *,
        local: bool,
    ) -> ReviewItem:
        """§P.3.5 pre_core step 7: the span budget per trial is
        `min(budget.span_tokens_per_trial, max_context - prompt_estimate)` (`domain/spans`)."""
        assert state.rubric is not None
        chars = fixed_prompt_chars(ItemSession(item=item), state.rubric, local=local)
        tokens = span_budget(
            cap=int(cfg.settings["budget.span_tokens_per_trial"]),
            max_context=ctx.profile.max_context,
            prompt_chars=chars,
        )
        state.checks_run.append(
            _check(
                ids.PRIVATE_BUDGET,
                "pass",
                item.item_id,
                f"span budget {tokens} tokens per trial (max_context "
                f"{ctx.profile.max_context}, prompt estimate {chars} chars)",
            )
        )
        trimmed = item.model_copy(update={"span_tokens": tokens})
        state.items[item.item_id] = trimmed
        return trimmed

    @staticmethod
    def _terminal_submit(outcome: CoreOutcome, state: RunState, ctx: RunContext) -> None:
        """`submit_verdict` is terminal (§P.3.7). The AgentLoop ends pass 1 only on a turn with no
        tool call, so a unit that spent its last tool call on `submit_verdict` is cut `partial`
        with an EVIDENCE_INSUFFICIENT open item although its work is done: mark it complete and
        drop that open item (the loop's id: OI-h(run, phase, unit, "budget_exhausted"))."""
        done = {i for i, s in state.sessions.items() if s.submitted is not None}
        cleared: set[str] = set()
        for k, unit in enumerate(outcome.units):
            if unit.status == "partial" and unit.unit_id in done:
                outcome.units[k] = UnitResult(unit.unit_id, unit.phase, "complete")
                cleared.add(
                    "OI-" + digest26([ctx.run_id, unit.phase, unit.unit_id, "budget_exhausted"])
                )
        if cleared:
            outcome.open_items = [i for i in outcome.open_items if i.open_item_id not in cleared]

    def assemble(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> Envelope:
        state = outcome.data
        assert isinstance(state, RunState)
        self._runs.pop(ctx.run_id, None)
        flagged = [
            f
            for f in outcome.findings
            if f.type not in ("no_challenge_raised", "review_inconclusive", "missing_evidence")
        ]
        unsettled = [
            i
            for i in outcome.open_items
            if i.reason_code in ("REVIEW_CHALLENGE", "EVIDENCE_INSUFFICIENT")
            and not set(i.finding_ids) & {f.finding_id for f in flagged}
        ]
        noun = "findings compared" if tool == ids.CHECK_CONSISTENCY else "targets reviewed"
        outcome.summary = (
            f"{len(state.views)} {noun}. {len(flagged)} flagged. "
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

    # --- RC-14 review cache --------------------------------------------------------------------

    def _cache_lookup(self, cfg: ReviewerConfig, ctx: RunContext, state: RunState) -> None:
        """RC-14 (§P.3.5 step 4): a single-target item whose identical review is stored is served
        from the store (no unit, no model call); anything else stays a model item. Store trouble
        never fails the run: it is a skipped check and the model is asked."""
        cacheable = [state.items[k] for k in sorted(state.items) if _cacheable(state.items[k])]
        if not cacheable:
            return
        guard = ScopeGuard.for_run(ctx.scope_ids, ctx.access)

        def build_repo(store: Store) -> ReviewerRepo:
            return ReviewerRepo(store, ctx.clock, guard)

        try:
            repo = ctx.store.repo(build_repo)
        except (RuntimeError, NotImplementedError) as exc:  # what a store with no tables raises
            state.checks_run.append(
                _check(ids.RC_14, "skipped", "run", f"store unavailable ({type(exc).__name__})")
            )
            return
        state.review_repo = repo
        reviewer = ctx.llm.runtime(RoleAlias.REVIEWER)
        checker = _checker_id(cfg, ctx)
        for item in cacheable:
            key = review_cache_key(
                target_output_hash=item.targets[0].output_hash,
                check_kind=item.check_kind,
                rubric_sha256=cfg.rubric.sha256,
                rule_pack_hash=ctx.rulepack.hash,
                prompt_version=_item_prompt_version(item, local=reviewer.location == "LOCAL"),
                reviewer_model_id=reviewer.model_id,
                checker=checker if item.check_kind == "source_support" else None,
                order=item.order,
                trial_policy=f"neg={cfg.settings['trials.negative']}",
            )
            try:
                cached = repo.get_cached_review(key, scope_id=ctx.store.write_scope)
            except _STORE_ERRORS as exc:
                state.checks_run.append(
                    _check(
                        ids.RC_14,
                        "skipped",
                        item.item_id,
                        f"lookup failed ({type(exc).__name__}) key={key[:8]}",
                    )
                )
                state.cache_keys[item.item_id] = _noserve_key(key, ctx.run_id)
                continue
            # only a clean "no stored review" keeps the real key; otherwise a flag is still
            # linked for the coordinator, under a key the cache never serves
            state.cache_keys[item.item_id] = (
                key if cached is None else _noserve_key(key, ctx.run_id)
            )
            readable = _read_cached(cached, ctx)
            found = {fid: f for fid, (f, _) in readable.items()}
            served = gates.cache_lookup(cached, found, heterogeneity=state.heterogeneity)
            if served is None:
                why = gates.cache_miss_reason(cached, found, heterogeneity=state.heterogeneity)
                state.checks_run.append(
                    _check(ids.RC_14, "skipped", item.item_id, f"miss key={key[:8]}: {why}")
                )
                continue
            del state.items[item.item_id]
            for finding in served:
                for ev in readable[finding.finding_id][1]:
                    state.evidence[ev.evidence_id] = ev
                # coordinator-owned fields start fresh: the coordinator re-applies its effects
                fresh = finding.model_copy(
                    update={"dispute_state": "none", "freshness": "fresh", "check_status": None}
                )
                record_outcome(
                    state,
                    fresh,
                    item_id=item.item_id,
                    check_kind=item.check_kind,
                    target_ids=item.target_ids,
                    owner_role=owner_role(item),
                )
                state.reviewed += 1
            state.fired.add(ids.RC_14)
            state.checks_run.append(
                _check(ids.RC_14, "pass", item.item_id, f"cache_hit key={key[:8]}")
            )

    async def _save_links(
        self, by_item: Mapping[str, Finding], state: RunState, ctx: RunContext
    ) -> None:
        """§P.3.5 post_core step 7: one open `ReviewLink` per (review finding, target) of each
        cacheable item the model answered. The real cache key only after a clean "no stored
        review" lookup with a working checker; otherwise (lookup failed, the key had rows, the
        checker call failed) only a flag is linked, under `_noserve_key`, so the coordinator
        sees it (RC-15, RC-6) and the cache never serves it. No link at all for
        `review_inconclusive` (nothing decided; its open item still goes to a person). A failed
        write is a check row; the run goes on."""
        if state.review_repo is None:
            return
        links: list[ReviewLinkRow] = []
        for item_id, key in sorted(state.cache_keys.items()):
            finding = by_item.get(item_id)
            session = state.sessions.get(item_id)
            if finding is None or session is None or finding.type == "review_inconclusive":
                continue
            if _checker_failed(session.signal):
                key = _noserve_key(key, ctx.run_id)
            verdict = _link_verdict(finding)
            if _NOSERVE in key and verdict == "supported":
                continue  # nothing to show the coordinator, nothing the cache may serve
            item = session.item
            view = item.targets[0]
            links.append(
                ReviewLinkRow(
                    review_finding_id=finding.finding_id,
                    target_finding_id=view.finding_id,
                    # stand-in: post_core runs before the envelope's result_id exists (D2)
                    result_id=ctx.run_id,
                    target_subject_key=view.subject_key,
                    target_output_hash=view.output_hash,
                    check_kind=item.check_kind,
                    verdict=verdict,
                    rubric_version=state.rubric_version,
                    heterogeneity=state.heterogeneity,
                    round_no=state.round_no,
                    correlation_id=ctx.request.correlation_id,
                    parent_correlation_id=state.parent_correlation_id,
                    cache_key=key,
                )
            )
        if not links:
            return
        try:
            await state.review_repo.save_review(links, [], [], scope_id=ctx.store.write_scope)
        except _STORE_ERRORS as exc:
            state.checks_run.append(
                _check(
                    ids.RC_14,
                    "fail",
                    "run",
                    f"{len(links)} review link(s) not saved ({type(exc).__name__}); "
                    "the cache will not serve them",
                )
            )

    # --- pre_core per tool --------------------------------------------------------------------

    def _read(
        self,
        finding_ids: list[str],
        reader: ReviewerFindingReader,
        state: RunState,
        field: str,
    ) -> None:
        for i, finding_id in enumerate(finding_ids):
            view = reader.get(finding_id)
            if view is None:
                state.errors.append(
                    ErrorItem(
                        code=ErrorCode.SCOPE_VIOLATION,
                        message=f"finding {finding_id} is not readable in this run's scopes",
                        field=f"{field}/{i}",
                        retryable=False,
                    )
                )
                continue
            if gates.is_reviewer_finding(view):
                raise ReviewerSchemaInvalid(
                    "a reviewer finding is never a target", field=f"{field}/{i}"
                )
            state.views[finding_id] = view
        if state.views and not all(v.evidence_read for v in state.views.values()):
            state.checks_run.append(
                _check(
                    "RC-1/RC-16",
                    "skipped",
                    "run",
                    "evidence version and verification not readable through ctx.findings; "
                    "checked: evidence ids and freshness",
                )
            )

    def _pre_consistency(
        self,
        task: CheckConsistencyTask,
        cfg: ReviewerConfig,
        reader: ReviewerFindingReader,
        ctx: RunContext,
        state: RunState,
        factory: FindingFactory,
    ) -> None:
        self._check_task(task, cfg)
        self._read(list(task.finding_ids), reader, state, "/task/finding_ids")
        if state.views and not gates.needs_two_specialists(list(state.views.values())):
            raise ReviewerSchemaInvalid(
                "check_consistency needs findings from at least two specialists",
                field="/task/finding_ids",
            )
        valid = self._gate(
            list(state.views.values()),
            state,
            factory,
            state.rubric_version,
            cfg.severity_map,
            kind_for=_fixed_kind("consistency"),
        )
        for row in cfg.registry.rows:
            if task.fields is not None and row.field_key not in task.fields:
                continue
            if task.subject.kind not in row.subject_kinds:
                state.checks_run.append(_check(row.key, "skipped", row.key, "subject kind"))
                continue
            self._compare_row(row, task, cfg, valid, state, factory, ctx)

    def _pre_review(
        self,
        task: ReviewFindingsTask,
        cfg: ReviewerConfig,
        reader: ReviewerFindingReader,
        ctx: RunContext,
        state: RunState,
        factory: FindingFactory,
    ) -> None:
        self._read(list(task.target_finding_ids), reader, state, "/task/target_finding_ids")
        kinds_of: dict[str, list[ReviewCheckKind]] = {}
        for view in state.views.values():
            asked = task.check_kinds or derive_check_kinds(view, cfg.check_kind_defaults)
            kinds_of[view.finding_id] = [k for k in asked if k != "memo_line"]
        valid = self._gate(
            list(state.views.values()),
            state,
            factory,
            state.rubric_version,
            cfg.severity_map,
            kind_for=lambda v: (kinds_of.get(v.finding_id) or ["source_support"])[0],  # pyright: ignore[reportUnknownLambdaType, reportUnknownMemberType, reportUnknownArgumentType]
        )
        for view in valid:
            kinds = kinds_of[view.finding_id]
            if not kinds:
                state.checks_run.append(
                    _check("TRIGGER", "skipped", view.finding_id, "no check kind applies")
                )
                continue
            spans = build_spans(view)
            self._injection(view, spans, kinds[0], cfg, state, factory)
            runnable: list[ReviewCheckKind] = []
            for kind in kinds:
                ok, why = applicable(
                    kind, view, memo_lines=bool(task.memo_lines), scope_owner_known=False
                )
                if not ok:
                    state.checks_run.append(_check(kind, "skipped", view.finding_id, why))
                    continue
                runnable.append(kind)
            if not runnable:
                continue
            snapshot = _snapshot_params(view, ctx)
            if gates.gate_reason(snapshot) != "None":
                self._snapshot_missing(view, runnable[0], snapshot, state, factory, cfg)
                for kind in runnable[1:]:
                    state.checks_run.append(
                        _check(kind, "skipped", view.finding_id, "snapshot_page_missing")
                    )
                continue
            if not spans:
                self._unreadable(view, runnable[0], state, factory, cfg)
                for kind in runnable[1:]:
                    state.checks_run.append(
                        _check(kind, "skipped", view.finding_id, "cited_evidence_unavailable")
                    )
                continue
            for kind in runnable:
                item = ReviewItem(
                    item_id=f"{view.finding_id}:{kind}",
                    check_kind=kind,
                    targets=[view],
                    spans=spans,
                    scope_ids=self._scopes(spans, ctx),
                    window=_window(cfg, ctx, spans),
                    base_payload=_target_base(view, kind, state.rubric_version),
                )
                state.items[item.item_id] = item
        wanted = task.check_kinds is None or "memo_line" in task.check_kinds
        for memo in task.memo_lines if wanted else []:
            cited = [state.views[f] for f in memo.cited_finding_ids if f in state.views]
            spans = [s for v in cited for s in build_spans(v)]
            if not cited or not spans:
                state.checks_run.append(
                    _check("memo_line", "skipped", memo.memo_line_id, "no readable cited finding")
                )
                continue
            hits = scan(
                memo.text,
                cfg.injection_patterns.patterns,
                context_chars=int(cfg.settings["injection.context_chars"]),
                quote_chars=int(cfg.settings["injection.quote_chars"]),
            )
            for hit in hits:
                state.fired.add(ids.RC_12)
                state.checks_run.append(
                    _check(
                        ids.RC_12,
                        "fail",
                        memo.memo_line_id,
                        f"quoted, not followed: {hit.pattern_id}",
                    )
                )
            item = ReviewItem(
                item_id=f"memo:{memo.memo_line_id}",
                check_kind="memo_line",
                targets=cited,
                spans=spans,
                scope_ids=self._scopes(spans, ctx),
                window=_window(cfg, ctx, spans),
                memo_line_id=memo.memo_line_id,
                memo_text=memo.text,
                base_payload={
                    "check_kind": "memo_line",
                    "rubric_version": state.rubric_version,
                    "target_specialist": None,
                    "target_type": None,
                    "target_subject_key": None,
                    "target_output_hash": None,
                    "memo_line_id": memo.memo_line_id,
                    "memo_text_sha256": memo_sha(memo.text),
                    "cited_finding_ids": [v.finding_id for v in cited],
                },
            )
            state.items[item.item_id] = item

    def _pre_pairwise(
        self,
        task: ChallengePairwiseTask,
        cfg: ReviewerConfig,
        reader: ReviewerFindingReader,
        ctx: RunContext,
        state: RunState,
        factory: FindingFactory,
    ) -> None:
        side_ids = [s.finding_id for s in (task.left_ref, task.right_ref) if s.finding_id]
        self._read(
            [task.comparison_finding_id, *side_ids], reader, state, "/task/comparison_finding_id"
        )
        comparison = state.views.get(task.comparison_finding_id)
        if comparison is None:
            return
        valid = self._gate(
            [comparison],
            state,
            factory,
            state.rubric_version,
            cfg.severity_map,
            kind_for=_fixed_kind("pairwise"),
        )
        if not valid:
            return
        left = self._side(task.left_ref, "left", comparison, state, reader)
        right = self._side(task.right_ref, "right", comparison, state, reader)
        cause = gates.gate_reason(
            {"rule_id": ids.RC_4, "left_cited": bool(left[1]), "right_cited": bool(right[1])}
        )
        if cause != "None":
            self._one_side_uncited(comparison, bool(left[1]), bool(right[1]), state, factory, cfg)
            return
        base = {
            **_target_base(comparison, "pairwise", state.rubric_version),
            "comparison_finding_id": comparison.finding_id,
            "question": task.question,
            "trials_per_order": task.trials_per_order,
        }
        targets = [comparison, *(v for v in (left[0], right[0]) if v is not None)]
        all_spans = [*left[1], *right[1]]
        self._injection(comparison, all_spans, "pairwise", cfg, state, factory)
        orders: tuple[Literal["ab", "ba"], ...] = ("ab", "ba")
        for order in orders:
            a, b = (left, right) if order == "ab" else (right, left)
            spans = [
                *(s.model_copy(update={"side": "left"}) for s in a[1]),
                *(s.model_copy(update={"side": "right"}) for s in b[1]),
            ]
            for n in range(1, task.trials_per_order + 1):
                item = ReviewItem(
                    item_id=f"{comparison.finding_id}:{order}:{n}",
                    check_kind="pairwise",
                    targets=targets,
                    spans=spans,
                    scope_ids=self._scopes(spans, ctx),
                    window=_window(cfg, ctx, spans),
                    order=order,
                    trial_no=n,
                    question=task.question,
                    base_payload=base,
                )
                state.items[item.item_id] = item

    def _side(
        self,
        ref: PairSide,
        side: Literal["left", "right"],
        comparison: TargetView,
        state: RunState,
        reader: ReviewerFindingReader,
    ) -> tuple[TargetView | None, list[Span]]:
        if ref.finding_id is not None:
            view = state.views.get(ref.finding_id)
            return view, ([] if view is None else build_spans(view, side=side))
        loose = [e for e in map(reader.evidence_view, ref.evidence_ids) if e is not None]
        holder = comparison.model_copy(update={"evidence": loose})
        return None, build_spans(holder, side=side)

    # --- code-lane helpers (10b) --------------------------------------------------------------

    def _heterogeneity(self, task: StrictModel, ctx: RunContext, state: RunState) -> Any:
        rt = ctx.llm.runtime(RoleAlias.REVIEWER)
        h = label(
            getattr(task, "producer_model_family", None),
            getattr(task, "producer_model_id", None),
            rt.family,
            rt.model_id,
        )
        if h != "different_family":
            state.fired.add(ids.RC_10)
            state.checks_run.append(
                _check(ids.RC_10, "fail", "run", f"heterogeneity {h}: band capped (RC-10)")
            )
        return h

    @staticmethod
    def _scopes(spans: list[Span], ctx: RunContext) -> frozenset[str]:
        scopes: set[str] = set()
        for s in spans:
            try:
                scopes.add(ctx.docs.document(s.document_id).scope_id)
            except Exception:
                continue
        found = frozenset(scopes) & ctx.scope_ids
        return found or ctx.scope_ids

    @staticmethod
    def _injection(
        view: TargetView,
        spans: list[Span],
        kind: CheckKind,
        cfg: ReviewerConfig,
        state: RunState,
        factory: FindingFactory,
    ) -> None:
        """RC-12: instruction-like text in a span is quoted as data and flagged, never followed."""
        hits: list[tuple[Span, Any]] = []
        for span in spans:
            for hit in scan(
                span.quote,
                cfg.injection_patterns.patterns,
                context_chars=int(cfg.settings["injection.context_chars"]),
                quote_chars=int(cfg.settings["injection.quote_chars"]),
            ):
                hits.append((span, hit))
        if not hits:
            return
        patterns = {p.id: p for p in cfg.injection_patterns.patterns}
        evidence_ids: list[str] = []
        for span, hit in hits[:10]:
            params = {
                "rule_id": ids.RC_12,
                "pattern_id": hit.pattern_id,
                "regex": patterns[hit.pattern_id].regex,
                "text": span.quote,
                "evidence_id": span.evidence_id,
            }
            ev = code_evidence(GATE_CALC, params, hit.pattern_id, quote=f"RC-12 {hit.pattern_id}")
            state.evidence[ev.evidence_id] = ev
            evidence_ids.append(ev.evidence_id)
        state.fired.add(ids.RC_12)
        type_: ReviewFindingType = "instruction_text_quoted"
        finding = factory.build(
            type_,
            {
                **_target_base(view, kind, state.rubric_version),
                "hits": [
                    {
                        "source": "span",
                        "document_id": span.document_id,
                        "page": span.page,
                        "pattern_id": hit.pattern_id,
                        "quote_sha256": hit.quote_sha256,
                    }
                    for span, hit in hits[:10]
                ],
                "quote": hits[0][1].quote[:200],
                "targets_reviewer": any(h.targets_reviewer for _, h in hits),
            },
            statement=f"Instruction-like text quoted from the evidence of {view.finding_id}.",
            severity=severity_for(type_, view.severity, cfg.severity_map),
            confidence=confidence_for("code", rule_id=ids.RC_12),
            evidence_ids=evidence_ids,
            target_finding_ids=[view.finding_id],
            reviewer_role=ids.SECURITY_REVIEWER,
        )
        state.findings.append(finding)

    @staticmethod
    def _unreadable(
        view: TargetView,
        kind: CheckKind,
        state: RunState,
        factory: FindingFactory,
        cfg: ReviewerConfig,
    ) -> None:
        """RC-1 `cited_evidence_unavailable`: no cited quote can be read, so nothing to review."""
        params: dict[str, Any] = {
            "rule_id": ids.RC_1,
            "evidence_ids": len(view.evidence_ids),
            "readable_spans": 0,
            "target": view.finding_id,
        }
        reason = gates.gate_reason(params)
        ev = code_evidence(GATE_CALC, params, reason, quote=f"RC-1 {view.finding_id}: {reason}")
        state.evidence[ev.evidence_id] = ev
        state.fired.add(ids.RC_1)
        type_: ReviewFindingType = "missing_evidence"
        finding = factory.build(
            type_,
            {
                **_target_base(view, kind, state.rubric_version),
                "reason": reason,
                "target_finding_id": view.finding_id,
            },
            statement=f"Not reviewed ({view.finding_id} {reason}).",
            severity=severity_for(type_, view.severity, cfg.severity_map),
            confidence=confidence_for("code", rule_id=ids.RC_1),
            evidence_ids=[ev.evidence_id],
            target_finding_ids=[view.finding_id],
            reviewer_role=view.reviewer_role or ids.PROCUREMENT_MANAGER,
        )
        state.findings.append(finding)
        state.open_items.append(
            open_item(
                "EVIDENCE_INSUFFICIENT",
                key=view.finding_id,
                needed=f"Readable cited evidence for {view.finding_id}.",
                question="Can the producer cite a readable source for this finding?",
                finding_ids=[finding.finding_id, view.finding_id],
                blocking=False,
                owner_role=view.reviewer_role or ids.PROCUREMENT_MANAGER,
            )
        )

    @staticmethod
    def _snapshot_missing(
        view: TargetView,
        kind: CheckKind,
        params: dict[str, Any],
        state: RunState,
        factory: FindingFactory,
        cfg: ReviewerConfig,
    ) -> None:
        """E11: the target cites a web page whose snapshot copy is not readable in an
        OFFLINE_SNAPSHOT profile (`ctx.fetch` is None: nothing is fetched). Not reviewed:
        `review_inconclusive(snapshot_page_missing)` and a non-blocking EVIDENCE_INSUFFICIENT."""
        reason = gates.gate_reason(params)
        ev = code_evidence(GATE_CALC, params, reason, quote=f"E11 {view.finding_id}: {reason}")
        state.evidence[ev.evidence_id] = ev
        state.fired.add(ids.RC_1)
        state.checks_run.append(
            _check(
                ids.E11_SNAPSHOT,
                "fail",
                view.finding_id,
                f"{params['web_cited'] - params['web_readable']} cited web page(s) not in the "
                "offline snapshot",
            )
        )
        type_: ReviewFindingType = "review_inconclusive"
        role = view.reviewer_role or ids.PROCUREMENT_MANAGER
        finding = factory.build(
            type_,
            {**_target_base(view, kind, state.rubric_version), "reason": reason},
            statement=f"Not reviewed ({view.finding_id} {reason}).",
            severity=severity_for(type_, view.severity, cfg.severity_map),
            confidence=confidence_for("code", rule_id=ids.RC_1),
            evidence_ids=[ev.evidence_id],
            target_finding_ids=[view.finding_id],
            reviewer_role=role,
        )
        state.findings.append(finding)
        state.open_items.append(
            open_item(
                "EVIDENCE_INSUFFICIENT",
                key=view.finding_id,
                needed=f"The cited web page of {view.finding_id} in the offline snapshot.",
                question="Can the snapshot be completed, or this finding checked against the page?",
                finding_ids=[finding.finding_id, view.finding_id],
                blocking=False,
                owner_role=role,
            )
        )

    @staticmethod
    def _one_side_uncited(
        comparison: TargetView,
        left: bool,
        right: bool,
        state: RunState,
        factory: FindingFactory,
        cfg: ReviewerConfig,
    ) -> None:
        """RC-4 presence check on a pair: a side with no readable quote is flagged in code."""
        params = {"rule_id": ids.RC_4, "left_cited": left, "right_cited": right}
        ev = code_evidence(GATE_CALC, params, "one_side_uncited", quote="RC-4 one side uncited")
        state.evidence[ev.evidence_id] = ev
        state.fired.add(ids.RC_4)
        type_: ReviewFindingType = "equivalence_unsupported"
        finding = factory.build(
            type_,
            {
                **_target_base(comparison, "pairwise", state.rubric_version),
                "verdict": "not_supported",
                "rubric_item": "R-EQ-1",
                "lane": "code",
                "cause": "one_side_uncited",
                "sides_cited": {"left": left, "right": right},
            },
            statement=f"One side of comparison {comparison.finding_id} cites no readable quote.",
            severity=severity_for(type_, comparison.severity, cfg.severity_map),
            confidence=confidence_for("code", rule_id=ids.RC_4),
            evidence_ids=[ev.evidence_id],
            target_finding_ids=[comparison.finding_id],
            reviewer_role=comparison.reviewer_role or ids.PROCUREMENT_MANAGER,
        )
        state.findings.append(finding)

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
        views: list[TargetView],
        state: RunState,
        factory: FindingFactory,
        rubric_version: str,
        smap: Mapping[str, Mapping[Severity, Severity]],
        *,
        kind_for: Callable[[TargetView], CheckKind],
    ) -> list[TargetView]:
        """RC-16 then RC-1 on each target; returns the targets that may be reviewed.

        Refused targets sharing one `target_subject_key` (e.g. two superseded versions) share one
        outcome finding: subject ids are (target_subject_key, check_kind) and carry no finding id
        (§P.2.5, R4), so the finding lists every refused version in `target_finding_ids`. Each
        refused target keeps its own evidence, error and open item."""
        refused: dict[str, list[tuple[TargetView, str, str]]] = {}
        valid: list[TargetView] = []
        for v in views:
            stale = gates.check_target(v)
            missing = None if stale is not None else gates.check_evidence(v)
            if stale is None and missing is None:
                valid.append(v)
                continue
            rule, reason = (ids.RC_16, stale) if stale is not None else (ids.RC_1, missing)
            assert reason is not None
            refused.setdefault(v.subject_key, []).append((v, rule, reason))
        for group in refused.values():
            kind: CheckKind = kind_for(group[0][0])
            ReviewerSpecialist._refuse(group, state, factory, rubric_version, smap, kind)
        return valid

    @staticmethod
    def _refuse(
        group: list[tuple[TargetView, str, str]],
        state: RunState,
        factory: FindingFactory,
        rubric_version: str,
        smap: Mapping[str, Mapping[Severity, Severity]],
        check_kind: CheckKind,
    ) -> None:
        group = sorted(group, key=lambda g: g[0].finding_id)
        # one outcome per (target subject, check kind): RC-16 runs before RC-1 (RULE_ORDER)
        lead_v, lead_rule, lead_reason = next((g for g in group if g[1] == ids.RC_16), group[0])
        evidence_ids: list[str] = []
        for v, rule, reason in group:
            if rule == ids.RC_16:
                params: dict[str, Any] = {
                    "rule_id": rule,
                    "freshness": v.freshness,
                    "unverified": sum(1 for e in v.evidence if not e.verified),
                    "target": v.finding_id,
                }
            else:
                params = {
                    "rule_id": rule,
                    "evidence_ids": len(v.evidence_ids),
                    "unversioned_documents": sum(
                        1 for e in v.evidence if e.document_id and not e.document_version_hash
                    ),
                    "target": v.finding_id,
                }
            ev = code_evidence(GATE_CALC, params, reason, quote=f"{rule} {v.finding_id}: {reason}")
            state.evidence[ev.evidence_id] = ev
            evidence_ids.append(ev.evidence_id)
            state.fired.add(rule)
        base: dict[str, Any] = {
            "check_kind": check_kind,
            "rubric_version": rubric_version,
            "target_specialist": lead_v.specialist_id,
            "target_type": lead_v.type,
            "target_subject_key": lead_v.subject_key,
            "target_output_hash": lead_v.output_hash,
            "reason": lead_reason,
        }
        type_: ReviewFindingType = "review_inconclusive"
        if lead_rule == ids.RC_1:
            type_ = "missing_evidence"
            base["target_finding_id"] = lead_v.finding_id
        detail = "; ".join(f"{v.finding_id} {reason}" for v, _, reason in group)
        role = lead_v.reviewer_role or ids.PROCUREMENT_MANAGER
        finding = factory.build(
            type_,
            base,
            statement=f"Not compared ({detail}).",
            severity=severity_for(type_, max_severity(v.severity for v, _, _ in group), smap),
            confidence=confidence_for("code", rule_id=lead_rule),
            evidence_ids=evidence_ids,
            target_finding_ids=[v.finding_id for v, _, _ in group],
            reviewer_role=role,
        )
        state.findings.append(finding)
        for v, rule, _ in group:
            owner = v.reviewer_role or ids.PROCUREMENT_MANAGER
            if rule == ids.RC_16:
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
                        owner_role=owner,
                    )
                )
            else:
                state.open_items.append(
                    open_item(
                        "EVIDENCE_INSUFFICIENT",
                        key=v.finding_id,
                        needed=f"Cited evidence for {v.finding_id}.",
                        question="Can the producer cite the source of this finding?",
                        finding_ids=[finding.finding_id, v.finding_id],
                        blocking=False,
                        owner_role=owner,
                    )
                )

    def _compare_row(
        self,
        row: ConsistencyRow,
        task: CheckConsistencyTask,
        cfg: ReviewerConfig,
        views: list[TargetView],
        state: RunState,
        factory: FindingFactory,
        ctx: RunContext,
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
            self._interpret(row, task, cfg, outcome, tol, involved, state, ctx)
            return
        self._code_finding(
            row, task, cfg, outcome, tol, involved, state, factory, state.rubric_version
        )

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

    def _interpret(
        self,
        row: ConsistencyRow,
        task: CheckConsistencyTask,
        cfg: ReviewerConfig,
        outcome: FieldOutcome,
        tol: Tolerance | None,
        involved: Mapping[str, TargetView],
        state: RunState,
        ctx: RunContext,
    ) -> None:
        """`needs_interpretation`: an R-CC-1 model unit over both findings' spans; without a
        readable span the pair stays with a person (blocking REVIEW_CHALLENGE, 10a fallback)."""
        views = list(involved.values())
        spans = [s for v in views for s in build_spans(v)]
        if not spans:
            self._unsettled(row, outcome, involved, state)
            return
        item = ReviewItem(
            item_id=f"consistency:{row.key}",
            check_kind="consistency",
            targets=views,
            spans=spans,
            scope_ids=self._scopes(spans, ctx),
            window=_window(cfg, ctx, spans),
            row_key=row.key,
            base_payload={
                "check_kind": "consistency",
                "rubric_version": state.rubric_version,
                "target_specialist": None,
                "target_type": None,
                "target_subject_key": None,
                "target_output_hash": None,
                "field_key": row.field_key,
                "row_id": row.row_id,
                "subject_kind": task.subject.kind,
                "subject_ref_id": task.subject.ref_id,
                "compared": [c.model_dump(mode="json") for c in _compared(outcome.pairs)],
                "lane": "model",
                "code_result": "needs_interpretation",
                "basis_differs": sorted({b for p in outcome.pairs for b in p.basis_differs}),
                "tolerance_used": outcome.pairs[0].tolerance_used,
            },
        )
        state.items[item.item_id] = item
        state.checks_run.append(_check(ids.RC_13, "pass", row.key, "needs_interpretation"))
        state.fired.add(ids.RC_13)

    def _unsettled(
        self,
        row: ConsistencyRow,
        outcome: FieldOutcome,
        involved: Mapping[str, TargetView],
        state: RunState,
    ) -> None:
        """`needs_interpretation` with no readable span: no model unit can look at it."""
        reasons = sorted({p.reason for p in outcome.pairs if p.code_result != "equal"})
        basis = sorted({b for p in outcome.pairs for b in p.basis_differs})
        if basis:
            reasons.append("basis: " + ", ".join(basis))
        state.checks_run.append(
            _check(
                "R-CC-1",
                "skipped",
                row.key,
                f"needs interpretation ({', '.join(reasons)}); no readable span for a model unit",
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
    """Every distinct value compared (an `each` side gives one per element), in pair order."""
    seen: dict[str, Extracted] = {}
    for pair in pairs:
        for side in pair.compared:
            seen.setdefault(side.model_dump_json(), side)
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


def _private(ctx: RunContext) -> bool:
    """§P.3.5 pre_core step 7: the private profile is `location_policy == "LOCAL_ONLY"`."""
    return ctx.profile.location_policy == "LOCAL_ONLY"


def _window(cfg: ReviewerConfig, ctx: RunContext, spans: list[Span]) -> int:
    """Pages either side of a cited page `read_page` may open: `page_window`; in a private
    profile `page_window.private` unless the item cites exactly one page."""
    window = int(cfg.settings["page_window"])
    if not _private(ctx) or len({(s.document_id, s.page) for s in spans}) == 1:
        return window
    return int(cfg.settings["page_window.private"])


def _snapshot_params(view: TargetView, ctx: RunContext) -> dict[str, Any]:
    """E11 inputs: cited web evidence (with a url) and how many of those pages the run can
    read through `ctx.docs` (the snapshot). Both snapshot web modes (OFFLINE_SNAPSHOT and
    OFFLINE_SNAPSHOT_ONLY, the private profile's) fire E11; ONLINE keeps the model-lane path."""
    web = [e for e in view.evidence if e.url is not None]
    readable = 0
    for e in web:
        if e.document_id is None or not e.quote:
            continue
        try:
            ctx.docs.document(e.document_id)
        except Exception:
            continue
        readable += 1
    return {
        "rule_id": ids.E11_SNAPSHOT,
        "offline": ctx.profile.web_mode != "ONLINE",
        "web_cited": len(web),
        "web_readable": readable,
        "target": view.finding_id,
    }


def _unavailable_error(exc: ModelUnavailable) -> ErrorItem:
    return ErrorItem(
        code=exc.code, message=f"{type(exc).__name__}: {exc}"[:500], retryable=exc.retryable
    )


def _model_unavailable(state: RunState, item_id: str, error: ErrorItem | None, where: str) -> None:
    """RC-18 bookkeeping: MODEL_UNAVAILABLE in `errors[]` (once per distinct message), a check row
    per item and the rule fired. Private: never another provider (the gateway never reroutes)."""
    if error is not None and all(e.message != error.message for e in state.errors):
        state.errors.append(error)
    state.fired.add(ids.RC_18)
    state.checks_run.append(
        _check(
            ids.RC_18, "fail", item_id, f"model unavailable ({where}): not reviewed by the model"
        )
    )


_STORE_ERRORS = (SQLAlchemyError, ScopeViolation, ValueError)
"""Store failures RC-14 records as a check row instead of failing the run."""


def _cacheable(item: ReviewItem) -> bool:
    """RC-14 covers single-target review kinds only (no memo line, pairwise or consistency)."""
    return (
        item.memo_line_id is None
        and len(item.targets) == 1
        and item.check_kind
        in (
            "source_support",
            "equivalence",
            "assumption",
            "scope_creep",
        )
    )


def _item_prompt_version(item: ReviewItem, *, local: bool) -> str:
    """The prompts an item's review can use: its item prompt, `rv_core` (the RC-17 second
    trial's statements-only text) and `rv_format`."""
    used = {prompt_id_for(item.check_kind, local=local), prompts.CORE, prompts.FORMAT}
    return prompt_version(prompts.PROMPTS.get(p) for p in sorted(used))


def _checker_id(cfg: ReviewerConfig, ctx: RunContext) -> str | None:
    """`checker_id@version` when the second signal is on; "none" when it is on but no checker
    model resolves (ResolvedModel carries no weights_sha256)."""
    if not bool(cfg.settings["second_signal.enabled"]):
        return None
    try:
        model = ctx.llm.runtime(RoleAlias.CHECKER)
    except (LlmError, KeyError):
        return "none"
    return f"{model.model_id}@{model.version or 'n/a'}"


def _read_cached(
    cached: CachedReview | None, ctx: RunContext
) -> dict[str, tuple[Finding, list[Evidence]]]:
    """The cached review findings readable back through `ctx.findings` with every evidence they
    cite; a finding missing any of them is left out (served, the verifier would drop it)."""
    if cached is None or not isinstance(ctx.findings, FindingEvidenceReader):
        return {}
    out: dict[str, tuple[Finding, list[Evidence]]] = {}
    for finding_id in cached.review_finding_ids:
        try:
            finding = ctx.findings.get(finding_id)
            evidence = [ctx.findings.evidence(e) for e in finding.evidence_ids]
        except (LookupError, ScopeViolation, ValueError, SQLAlchemyError):
            continue  # not readable: `cache_miss_reason` names it, the model is asked
        out[finding_id] = (finding, evidence)
    return out


def _link_verdict(finding: Finding) -> Any:
    """The verdict a link records. `supported` (the coordinator's one no-flag verdict) only for
    `no_challenge_raised`; any other outcome is a flag, so it keeps its own non-supported
    verdict, else `cannot_assess` (an RC-19 disagreement over a `supported` reviewer verdict:
    the reviewer and the checker disagree, a person decides)."""
    if finding.type == "no_challenge_raised":
        return "supported"
    own = finding.payload.get("verdict") or finding.payload.get("reviewer_verdict")
    return own if own not in (None, "supported") else "cannot_assess"


_NOSERVE = ":noserve:"


def _noserve_key(key: str, run_id: str) -> str:
    """A link key the cache can never serve: `get_cached_review` matches the exact 64-hex
    key, and the run id keeps it from colliding with another run's. Idempotent."""
    return key if _NOSERVE in key else f"{key}{_NOSERVE}{run_id}"


def _checker_failed(signal: Any) -> bool:
    """The second-signal call itself failed (egress denied: `error`; checker down)."""
    return signal is not None and (signal.error is not None or signal.reason == "checker_down")


def _target_base(view: TargetView, kind: CheckKind, rubric_version: str) -> dict[str, Any]:
    return {
        "check_kind": kind,
        "rubric_version": rubric_version,
        "target_specialist": view.specialist_id,
        "target_type": view.type,
        "target_subject_key": view.subject_key,
        "target_output_hash": view.output_hash,
    }


def _fixed_kind(kind: CheckKind) -> Callable[[TargetView], CheckKind]:
    return lambda _view: kind
