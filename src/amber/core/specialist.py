"""Specialist protocol, registry, RunContext and the deterministic shell (DOC3-overall §3.6).

LOCKED here (§3.13 L-10; rulings R5, R7-R10): the `Specialist` Protocol, `ToolEntry`, the
`RunContext` attribute list, `Phase` / `CoreUnit` fields and the `pre_validate` signature. A change
to any of them goes through the §3.13 contract-change process.

`BaseSpecialist.run()` is the shell, in this order: validate -> scope lock -> budget -> runner
(`PipelineRunner` or the agentic runner, through the `plan_core` unit scheduler) -> verifier ->
`rules().apply()` -> gates -> confidence -> status -> envelope. Specialists override the hooks
(`pre_validate`, `pre_core`, `plan_core`, `post_core`, `assemble`), never `run()`: a subclass that
defines `run` is refused at class creation, so every specialist keeps the same shell (bet B).
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from types import MappingProxyType
from typing import (
    TYPE_CHECKING,
    Any,
    ClassVar,
    Literal,
    Protocol,
    cast,
    final,
    runtime_checkable,
)

import yaml
from pydantic import ConfigDict, Field, ValidationError, model_validator

from amber.core.agent.budget import BudgetHandle
from amber.core.agent.pipeline import CoreOutcome, PipelineSpec, UnitScheduler
from amber.core.agent.prompts import prompt_version
from amber.core.contract.base import SCHEMA_VERSION, SpecialistId, Status, StrictModel, TaskSize
from amber.core.contract.envelope import (
    Access,
    CheckRun,
    DependsOn,
    Envelope,
    ErrorItem,
    Request,
    Review,
    RunInfo,
    SpecialistRef,
)
from amber.core.contract.events import TraceBlobRef, register_domain_events
from amber.core.contract.evidence import Evidence, Locator
from amber.core.contract.finding import Finding
from amber.core.contract.ids import canonical_json, result_id
from amber.core.contract.registries import DataClass, ErrorCode, TolerantDataClass
from amber.core.errors import map_exception, register
from amber.core.ports import Clock
from amber.core.tools.base import ToolSet

if TYPE_CHECKING:
    from amber.core.fetch.gateway import FetchGateway
    from amber.core.ingest.models import DocumentRecord, PageData, TableData, Token
    from amber.core.llm.gateway import LLMGateway

__all__ = [
    "DEFAULT_PHASE",
    "SPECIALISTS",
    "BaseSpecialist",
    "BlobHandle",
    "BudgetCaps",
    "CorePlan",
    "CoreUnit",
    "DocumentReader",
    "EventHandle",
    "FindingEvidenceReader",
    "FindingReader",
    "JurisdictionView",
    "Phase",
    "ProfileView",
    "RegistryReader",
    "RulePack",
    "RulePackView",
    "RunContext",
    "ScopeLockError",
    "Specialist",
    "SpecialistStore",
    "ToolEntry",
    "UnknownTool",
    "VerifierHandle",
    "VerifierOutcome",
    "get_specialist",
    "register_specialist",
]


# --- read-only views --------------------------------------------------------------------------


class BudgetCaps(StrictModel):
    """Per-size caps of a deployment profile (DOC3-private_deployment §P.2)."""

    tools: int = Field(ge=1)
    tokens: int = Field(ge=1)
    cost_usd: Decimal | None = Field(default=None, ge=0)
    wall_ms: int = Field(ge=1)


# TODO(A12-row1): ProfileView and BudgetCaps move to core/contract/tasks/deployment.py
# (CR-DOC3-private_deployment-02, ADR 0001); this copy carries exactly the accepted field list.
class ProfileView(StrictModel):
    """`ctx.profile`: read-only view of the deployment profile (CR-DOC3-private_deployment-02)."""

    id: str
    hash: str
    kind: Literal["cloud", "hybrid", "private"]
    version: int
    location_policy: Literal["LOCAL_ONLY", "CLOUD_ALLOWED", "HYBRID"]
    web_mode: Literal["ONLINE", "OFFLINE_SNAPSHOT", "OFFLINE_SNAPSHOT_ONLY"]
    max_budgets: dict[Literal["small", "medium", "large"], BudgetCaps]
    handoff_gate: Literal["auto", "operator"]
    max_parallel_units: int = Field(ge=1, le=16)
    max_context: int | None = None
    flags: dict[str, bool | int | str] = Field(default_factory=dict)
    specialists: dict[str, dict[str, bool | int | str]] = Field(default_factory=dict)


def _sha256(data: Any) -> str:
    return hashlib.sha256(canonical_json(data).encode()).hexdigest()


def _settings(raw: Mapping[str, Any], source: str) -> dict[str, Any]:
    """`settings: {key: {value, basis}}` -> {key: value}; a leaf without a basis fails."""
    settings: Any = raw.get("settings") or {}
    if not isinstance(settings, Mapping):
        raise ValueError(f"{source}: settings must be a mapping")
    out: dict[str, Any] = {}
    for key, leaf in settings.items():  # pyright: ignore[reportUnknownVariableType]
        if not isinstance(leaf, Mapping) or not leaf.get("basis") or "value" not in leaf:  # pyright: ignore[reportUnknownMemberType]
            raise ValueError(f"{source}: {key} needs {{value, basis}}")
        out[str(key)] = leaf["value"]  # pyright: ignore[reportUnknownArgumentType]
    return out


@dataclass(frozen=True)
class _ConfigView:
    id: str
    version: str
    hash: str
    values: Mapping[str, Any]

    def get(self, key: str, default: Any = None) -> Any:
        return self.values.get(key, default)

    def __getitem__(self, key: str) -> Any:
        return self.values[key]

    def __contains__(self, key: object) -> bool:
        return key in self.values


def _load_yaml(path: Path) -> dict[str, Any]:
    raw: Any = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"{path.name}: expected a mapping")
    mapping = cast("dict[Any, Any]", raw)
    return {str(k): v for k, v in mapping.items()}


@dataclass(frozen=True)
class JurisdictionView(_ConfigView):
    """`ctx.jurisdiction`: a jurisdiction profile (`config/jurisdictions/<id>.yaml`), read only.
    Keys are dotted (`document_precedence`, `prequal.restricted_templates_by_state`,
    `compliance.allow_disposition_suggestion`)."""

    @classmethod
    def load(cls, path: Path) -> JurisdictionView:
        raw = _load_yaml(path)
        if raw.get("id") != path.stem:
            raise ValueError(f"{path.name}: id must equal the file name ({path.stem})")
        return cls(
            id=str(raw["id"]),
            version=str(raw.get("version", "")),
            hash=_sha256(raw),
            values=MappingProxyType(_settings(raw, path.name)),
        )

    @property
    def document_precedence(self) -> Mapping[str, Any] | None:
        return self.get("document_precedence")


@dataclass(frozen=True)
class RulePackView(_ConfigView):
    """`ctx.rulepack`: this specialist's thresholds (`config/rulepacks/<folder>.yaml`) + version."""

    @classmethod
    def load(cls, path: Path) -> RulePackView:
        raw = _load_yaml(path)
        if not raw.get("version"):
            raise ValueError(f"{path.name}: a rule pack needs a version")
        return cls(
            id=path.stem,
            version=str(raw["version"]),
            hash=_sha256(raw),
            values=MappingProxyType(_settings(raw, path.name)),
        )

    @classmethod
    def empty(cls, specialist: str) -> RulePackView:
        return cls(id=specialist, version="n/a", hash=_sha256({}), values=MappingProxyType({}))


# --- run handles (protocols; adapters are built in core/wiring.py) ------------------------------


@runtime_checkable
class EventHandle(Protocol):
    """`ctx.events`: emit a core kind or one of this specialist's registered domain kinds."""

    def emit(self, kind: str, payload: Any, /) -> None: ...


@runtime_checkable
class BlobHandle(Protocol):
    """`ctx.blobs`: TraceBlobs of this run, each with a data_class."""

    def put(self, data: bytes, *, data_class: DataClass) -> TraceBlobRef: ...

    def get(self, ref: str) -> bytes: ...


@runtime_checkable
class DocumentReader(Protocol):
    """`ctx.docs`: pages, tokens, tables and `cite`, scope-checked (A4 `core.evidence`)."""

    def document(self, document_id: str) -> DocumentRecord: ...
    def page_count(self, document_id: str) -> int: ...
    def page(self, document_id: str, page_no: int) -> PageData: ...
    def tokens(self, document_id: str, page_no: int) -> tuple[Token, ...]: ...
    def tables(self, document_id: str) -> tuple[TableData, ...]: ...
    def cite(
        self,
        document_id: str,
        locator: Locator,
        quote: str | None = None,
        data_class: TolerantDataClass | None = None,
        *,
        side: str | None = None,
        tier: str | None = None,
        claim_supported: str | None = None,
    ) -> Evidence: ...
    def open_original(self, document_id: str) -> Path: ...


class VerifierOutcome(Protocol):
    """What the shell reads from a verifier result (A4 `VerifierResult`)."""

    @property
    def evidence_id(self) -> str: ...
    @property
    def verified(self) -> bool: ...
    @property
    def message(self) -> str: ...
    @property
    def checks(self) -> Mapping[str, Any]: ...


@runtime_checkable
class VerifierHandle(Protocol):
    """`ctx.verifier`: V1-V4 over evidence and findings (A4 `core.verifier.Verifier`)."""

    def verify(
        self, evidence: Evidence, claim: Any = None, *, finding_id: str | None = None
    ) -> VerifierOutcome: ...

    def verify_finding(
        self,
        finding: Finding,
        evidence: Mapping[str, Evidence],
        claims: Mapping[str, Any] | None = None,
    ) -> Sequence[VerifierOutcome]: ...


@runtime_checkable
class FindingReader(Protocol):
    """`ctx.findings`: upstream findings by id, field-allowlisted and price-gated."""

    def get(self, finding_id: str) -> Finding: ...

    def for_result(self, result_id: str) -> list[Finding]: ...


@runtime_checkable
class FindingEvidenceReader(FindingReader, Protocol):
    """A `ctx.findings` that also reads the evidence an upstream finding cites
    (CR-DOC3-reviewer_challenger-02, additive). `FindingReader` itself is unchanged, so readers
    without it stay valid: a specialist checks `isinstance(ctx.findings, FindingEvidenceReader)`
    and treats a reader without it as "evidence not readable"."""

    def evidence(self, evidence_id: str) -> Evidence:
        """One evidence by id, scope-checked (`ScopeViolation` for another scope, `KeyError` when
        unknown) and price-redacted like the findings it backs."""
        ...


@runtime_checkable
class RegistryReader(Protocol):
    """`ctx.registries`: snapshot loaders (SAM extract, licence files, ...) by source_id."""

    def sources(self) -> list[str]: ...

    async def query(self, source_id: str, query: Mapping[str, str]) -> list[Mapping[str, Any]]: ...


@runtime_checkable
class SpecialistStore(Protocol):
    """`ctx.store`: repositories for this specialist's own tables, bound to the run's guard."""

    @property
    def write_scope(self) -> str: ...

    def repo[R](self, repo_type: Callable[..., R]) -> R: ...


# --- the locked RunContext (L-10, R5, R10) ------------------------------------------------------


@dataclass(frozen=True)
class RunContext:
    """Every specialist hook and tool receives exactly this object (DOC3-overall §3.6)."""

    run_id: str
    request: Request
    specialist_id: SpecialistId
    tool: str
    size: TaskSize
    mode: Literal["agentic", "pipeline"]
    access: Access
    scope_ids: frozenset[str]
    profile: ProfileView
    jurisdiction: JurisdictionView
    rulepack: RulePackView
    clock: Clock
    budget: BudgetHandle
    llm: LLMGateway
    docs: DocumentReader
    findings: FindingReader
    store: SpecialistStore
    fetch: FetchGateway | None
    registries: RegistryReader
    events: EventHandle
    blobs: BlobHandle
    verifier: VerifierHandle
    follow_up_parent: SpecialistId | None
    depth: int


# --- Phase, CoreUnit, CorePlan (R7, R8) ---------------------------------------------------------


class Phase(StrictModel):
    name: str
    toolset_phase: str
    prompt_ids: list[str]
    budget_share: Decimal
    per_unit: bool = False
    guard: str | None = None

    @model_validator(mode="after")
    def _share(self) -> Phase:
        if not Decimal(0) < self.budget_share <= Decimal(1):
            raise ValueError(f"phase {self.name}: budget_share must be in (0, 1]")
        return self


class CoreUnit(StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True, arbitrary_types_allowed=True)

    unit_id: str
    scope_ids: frozenset[str]
    sub_budget: BudgetHandle


class CorePlan(StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True, arbitrary_types_allowed=True)

    phases: list[Phase]
    units: list[CoreUnit] | None = None

    @model_validator(mode="after")
    def _rules(self) -> CorePlan:
        if not self.phases:
            raise ValueError("a CorePlan has at least one phase")
        names = [p.name for p in self.phases]
        if len(set(names)) != len(names):
            raise ValueError(f"phase names must be unique: {names}")
        per_unit = [p for p in self.phases if p.per_unit]
        if len(per_unit) > 1:
            raise ValueError("at most one phase per plan may set per_unit")
        if sum((p.budget_share for p in self.phases), Decimal(0)) > Decimal(1):
            raise ValueError("phase budget shares sum to more than 1.0")
        if self.units is not None:
            if not per_unit:
                raise ValueError("units are given but no phase sets per_unit")
            ids = [u.unit_id for u in self.units]
            if len(set(ids)) != len(ids):
                raise ValueError(f"unit ids must be unique: {ids}")
        elif per_unit:
            raise ValueError("a per_unit phase needs units")
        return self

    def check_narrowing(self, ctx: RunContext) -> None:
        """Units only narrow: each unit's scopes are a subset of the run's, and its budget is a
        child of the run's (charges roll up) (§3.6)."""
        for unit in self.units or []:
            if not unit.scope_ids <= ctx.scope_ids:
                raise ScopeLockError(
                    f"unit {unit.unit_id} widens scopes: {sorted(unit.scope_ids - ctx.scope_ids)}"
                )
            if unit.sub_budget.parent is not ctx.budget:
                raise ValueError(f"unit {unit.unit_id}: sub_budget must be a child of ctx.budget")


DEFAULT_PHASE = Phase(name="core", toolset_phase="core", prompt_ids=[], budget_share=Decimal(1))
"""The default plan's only phase: one unit over the run's own scope and budget."""


# --- Specialist protocol and ToolEntry (L-10) ----------------------------------------------------


@dataclass(frozen=True)
class ToolEntry:
    task_model: type[StrictModel]
    result_types: tuple[str, ...]
    size_default: TaskSize
    description: str


class RulePack(Protocol):
    """Deterministic shell rules (ID'd). `apply` may add checks_run, open items and gates, drop
    or annotate findings, compute confidence in code, or preset `outcome.status`."""

    @property
    def version(self) -> str: ...

    def apply(self, outcome: CoreOutcome, ctx: RunContext) -> CoreOutcome: ...


@runtime_checkable
class Specialist(Protocol):
    id: SpecialistId
    version: str
    tools: Mapping[str, ToolEntry]

    def toolset(self, ctx: RunContext) -> ToolSet: ...
    def pipeline(self, tool: str) -> PipelineSpec: ...
    def rules(self) -> RulePack: ...
    async def run(self, tool: str, req: Request, ctx: RunContext) -> Envelope: ...


SPECIALISTS: dict[str, type[BaseSpecialist]] = {}
"""specialist id -> class, filled by `@register_specialist` when a specialist package imports."""


def register_specialist[S: type[BaseSpecialist]](cls: S) -> S:
    """Class decorator: registers a specialist on import of its package. A `DOMAIN_EVENTS` class
    attribute (short names) is registered under the specialist's own namespace (R10b)."""
    for attr in ("id", "version", "tools"):
        if not hasattr(cls, attr):
            raise TypeError(f"{cls.__name__} lacks {attr!r}")
    existing = SPECIALISTS.get(cls.id)
    if existing is not None and existing is not cls:
        raise ValueError(f"specialist {cls.id!r} is already registered by {existing.__name__}")
    domain_events = getattr(cls, "DOMAIN_EVENTS", None)
    if domain_events:
        register_domain_events(cls.id, domain_events)
    SPECIALISTS[cls.id] = cls
    return cls


def get_specialist(specialist_id: str) -> type[BaseSpecialist]:
    return SPECIALISTS[specialist_id]


# --- the shell ----------------------------------------------------------------------------------


class UnknownTool(KeyError):
    """The request names a tool this specialist does not have."""


class ScopeLockError(Exception):
    """The run context does not match the request (specialist, tool, scopes, access)."""


register(UnknownTool, ErrorCode.SCHEMA_INVALID, False)
register(ScopeLockError, ErrorCode.SCOPE_VIOLATION, False)


_STATUS_RANK: dict[str, int] = {
    "complete": 0,
    "abstained": 1,
    "partial": 2,
    "needs_human": 3,
    "blocked": 4,
}


class _NoRules:
    version = "n/a"

    def apply(self, outcome: CoreOutcome, ctx: RunContext) -> CoreOutcome:
        return outcome


class BaseSpecialist:
    """The deterministic shell every specialist subclasses (bet B)."""

    id: ClassVar[SpecialistId]
    version: ClassVar[str]
    tools: ClassVar[Mapping[str, ToolEntry]]
    max_parallel_units: ClassVar[int | None] = None
    """Lower `profile.max_parallel_units` for this specialist (it can never raise it)."""

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        if "run" in cls.__dict__:
            raise TypeError(
                f"{cls.__name__} overrides run(); specialists override hooks "
                "(pre_validate, pre_core, plan_core, post_core, assemble), never run()"
            )

    # --- protocol members a specialist provides ----------------------------------------------

    def toolset(self, ctx: RunContext) -> ToolSet:
        return ToolSet.empty()

    def pipeline(self, tool: str) -> PipelineSpec:
        raise NotImplementedError(f"{type(self).__name__} defines no pipeline for {tool!r}")

    def rules(self) -> RulePack:
        return _NoRules()

    # --- hooks -------------------------------------------------------------------------------

    def pre_validate(self, raw_task: dict[str, Any], ctx: RunContext) -> Envelope | None:
        """Raw-key scan before Pydantic validation (R9). Return an envelope (normally
        `self.policy_blocked(...)`) to end the run; never mutate the task or call a model."""
        return None

    async def pre_core(self, tool: str, task: StrictModel, ctx: RunContext) -> Any:
        """After validation, scope lock and budget; returns the specialist's run state (steps
        see it as `UnitState.data`), or an Envelope to end the run (a policy gate)."""
        return None

    def plan_core(self, ctx: RunContext) -> CorePlan:
        """Phases and units (R7). Default: one phase, one unit, the run's own scope and budget."""
        return CorePlan(phases=[DEFAULT_PHASE])

    async def post_core(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> CoreOutcome:
        """After the runner, before the verifier."""
        return outcome

    def assemble(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> Envelope:
        """Build the envelope from the outcome; the status is already decided."""
        return self._envelope(ctx, outcome)

    # --- envelopes the hooks can return ------------------------------------------------------

    def policy_blocked(
        self, ctx: RunContext, message: str, *, field: str | None = None
    ) -> Envelope:
        """`blocked` + `POLICY_BLOCKED` (pre_validate key scans, pre_core policy gates)."""
        error = ErrorItem(
            code=ErrorCode.POLICY_BLOCKED, message=message, field=field, retryable=False
        )
        return self._envelope(ctx, CoreOutcome(errors=[error], status="blocked", mode=ctx.mode))

    # --- the shell (never overridden) --------------------------------------------------------

    @final
    async def run(self, tool: str, req: Request, ctx: RunContext) -> Envelope:
        started = ctx.clock.now()
        try:
            entry = self.tools.get(tool)
            if entry is None:
                raise UnknownTool(f"{self.id} has no tool {tool!r}")
            # 1 validate: the raw-key scan comes first (R9)
            early = self.pre_validate(dict(req.task), ctx)
            if early is not None:
                return early
            task = entry.task_model.model_validate(req.task)
            # 2 scope lock
            self._scope_lock(tool, req, ctx)
            # 3 budget
            self._check_budget(ctx)
            state = await self.pre_core(tool, task, ctx)
            if isinstance(state, Envelope):
                return state
            # 4 runner, through the plan_core unit scheduler
            plan = self.plan_core(ctx)
            plan.check_narrowing(ctx)
            scheduler = UnitScheduler(
                toolset_for=self.toolset,
                spec=self.pipeline(tool),
                package=type(self).__module__.rpartition(".")[0],
                max_parallel_units=self.max_parallel_units,
            )
            outcome = await scheduler.run(plan, ctx, state)
            outcome = await self.post_core(tool, outcome, ctx)
            # 5 verifier
            self._verify(outcome, ctx)
            # 6 rules
            outcome = self.rules().apply(outcome, ctx)
            # 7 gates, 8 confidence, 9 status
            self._gates(outcome, ctx)
            self._confidence(outcome)
            outcome.status = self._status(outcome)  # type: ignore[assignment]
            # 10 envelope
            return self.assemble(tool, outcome, ctx)
        except ValidationError as exc:
            return self._error_envelope(ctx, exc, started, field="/task")
        except Exception as exc:
            return self._error_envelope(ctx, exc, started)

    # --- stages ------------------------------------------------------------------------------

    def _scope_lock(self, tool: str, req: Request, ctx: RunContext) -> None:
        if ctx.specialist_id != self.id or ctx.tool != tool or ctx.request is not req:
            raise ScopeLockError("run context does not belong to this request")
        if not ctx.scope_ids:
            raise ScopeLockError("a run needs at least one readable scope")
        if req.access is None or req.access != ctx.access:
            raise ScopeLockError("request access must be the coordinator-set ctx.access")

    def _check_budget(self, ctx: RunContext) -> None:
        caps = ctx.profile.max_budgets.get(ctx.size)
        if caps is None:
            raise ValueError(f"profile {ctx.profile.id} has no budget for size {ctx.size!r}")
        got = ctx.budget.caps
        if got.tools > caps.tools or got.tokens > caps.tokens or got.wall_ms > caps.wall_ms:
            raise ValueError(f"run budget {got} exceeds the profile's {ctx.size} caps")

    def _verify(self, outcome: CoreOutcome, ctx: RunContext) -> None:
        """V1-V4 on every cited evidence. A finding with no evidence, or with any evidence that
        does not verify, is dropped (every claim cites verified evidence; repair is A7's)."""
        kept: list[Finding] = []
        for finding in outcome.findings:
            if not finding.evidence_ids:
                self._drop(outcome, finding, "the finding cites no evidence")
                continue
            results = list(ctx.verifier.verify_finding(finding, outcome.evidence))
            for res in results:
                ctx.events.emit(
                    "verifier.result",
                    {
                        "claim_id": f"{finding.finding_id}:{res.evidence_id}",
                        "checks": _jsonable(res.checks),
                        "repair_attempt": 0,
                        "finding_id": finding.finding_id,
                        "evidence_id": res.evidence_id,
                    },
                )
                ev = outcome.evidence.get(res.evidence_id)
                if ev is not None and res.verified and not ev.verified:
                    outcome.evidence[res.evidence_id] = ev.model_copy(update={"verified": True})
            failed = [r for r in results if not r.verified]
            if failed:
                self._drop(outcome, finding, failed[0].message)
            else:
                kept.append(finding)
        outcome.findings = kept

    @staticmethod
    def _drop(outcome: CoreOutcome, finding: Finding, why: str) -> None:
        outcome.verifier_dropped.append(finding.finding_id)
        outcome.checks_run.append(
            CheckRun(
                check_id="VERIFIER",
                result="fail",
                location=finding.finding_id,
                message=f"dropped: {why}",
            )
        )

    def _gates(self, outcome: CoreOutcome, ctx: RunContext) -> None:
        for gate in outcome.gates:
            ctx.events.emit(
                "gate.fired",
                {
                    "rule_id": gate.rule_id,
                    "effect": gate.effect,
                    "finding_ids": list(gate.finding_ids),
                },
            )
            if gate.error is not None:
                outcome.errors.append(gate.error)

    def _confidence(self, outcome: CoreOutcome) -> None:
        """Confidence is computed in code (the rule pack), never read from model text: a
        released finding must carry a code-side method."""
        for finding in outcome.findings:
            if not finding.confidence.method:
                raise ValueError(f"finding {finding.finding_id} has no confidence method")

    def _status(self, outcome: CoreOutcome) -> Status:
        if outcome.budget_exhausted:
            unfinished = [
                f"{u.unit_id}[{u.phase}]: {', '.join(u.unfinished_steps)}"
                for u in outcome.units
                if u.status == "partial"
            ]
            outcome.errors.append(
                ErrorItem(
                    code=ErrorCode.BUDGET_EXHAUSTED,
                    message="budget exhausted; unfinished: " + "; ".join(unfinished),
                    retryable=False,
                )
            )
        if outcome.status is not None:
            return outcome.status
        candidates: list[str] = ["complete", *(gate.effect for gate in outcome.gates)]
        if any(item.blocking for item in outcome.open_items):
            candidates.append("needs_human")
        if outcome.budget_exhausted or outcome.verifier_dropped:
            candidates.append("partial")
        worst = max(candidates, key=_STATUS_RANK.__getitem__)
        if worst == "partial" and not outcome.findings:
            worst = "abstained"  # nothing verified to release
        return worst  # type: ignore[return-value]

    # --- envelope building -------------------------------------------------------------------

    def _depends_on(self, ctx: RunContext) -> list[DependsOn]:
        deps: list[DependsOn] = []
        for document_id in ctx.request.document_ids:
            record = ctx.docs.document(document_id)
            deps.append(
                DependsOn(
                    ref_id=document_id,
                    kind="document",
                    version=record.version,
                    content_hash=record.document_version_hash,
                )
            )
        for prefix, view in (("rulepack", ctx.rulepack), ("jurisdiction", ctx.jurisdiction)):
            deps.append(
                DependsOn(
                    ref_id=f"{prefix}:{view.id}",
                    kind="config",
                    version=view.version,
                    content_hash=view.hash,
                )
            )
        return deps

    def _envelope(
        self,
        ctx: RunContext,
        outcome: CoreOutcome,
        *,
        started: datetime | None = None,
        status: Status | None = None,
        safe_depends: bool = False,
    ) -> Envelope:
        final_status: Status = status or outcome.status or "complete"
        now = ctx.clock.now()
        cited = {e for f in outcome.findings for e in f.evidence_ids}
        evidence = [outcome.evidence[e] for e in sorted(cited) if e in outcome.evidence]
        used = ctx.budget.used()
        summary = outcome.summary or (
            f"{len(outcome.findings)} finding(s), {len(outcome.open_items)} open item(s); "
            f"status {final_status}."
        )
        try:
            depends_on = self._depends_on(ctx)
        except Exception:
            if not safe_depends:
                raise
            depends_on = []  # error envelopes never fail on their own provenance
        run = RunInfo(
            run_id=ctx.run_id,
            prompt_version=prompt_version(outcome.prompts),
            rule_pack_version=self._rule_version(),
            egress_log_ref=None,
            mode=outcome.mode,
            budget_used=used.as_dict(),
            duration_ms=max(0, int((now - started).total_seconds() * 1000))
            if started is not None
            else used.wall_ms,
            cost_estimate=used.cost if used.cost else None,
            profile_hash=ctx.profile.hash,
            weights_sha256=None,
            capability_downgrade=False,
            reviewer_same_family=False,
        )
        return Envelope(
            schema_version=SCHEMA_VERSION,
            request_id=ctx.request.request_id,
            correlation_id=ctx.request.correlation_id,
            result_id=result_id(
                {
                    "status": final_status,
                    "findings": [f.finding_id for f in outcome.findings],
                    "errors": [str(e.code) for e in outcome.errors],
                },
                {"request_id": ctx.request.request_id, "run_id": ctx.run_id},
            ),
            specialist=SpecialistRef(id=self.id, version=self.version),
            model_runtime=outcome.model_runtime,
            status=final_status,
            summary=summary,
            findings=outcome.findings,
            evidence=evidence,
            open_items=outcome.open_items,
            handoff_requests=outcome.handoff_requests,
            assumptions=outcome.assumptions,
            checks_run=outcome.checks_run,
            depends_on=depends_on,
            as_of=ctx.clock.today(),
            valid_until=None,
            created_at=now,
            review=Review(
                status="REQUIRED" if final_status == "needs_human" else "NOT_REQUIRED",
                reviewer_role=None,
            ),
            errors=outcome.errors,
            run=run,
        )

    def _rule_version(self) -> str:
        try:
            return self.rules().version
        except Exception:
            return "n/a"

    def _error_envelope(
        self, ctx: RunContext, exc: BaseException, started: datetime, *, field: str | None = None
    ) -> Envelope:
        mapping = map_exception(exc)
        error = ErrorItem(
            code=mapping.code,
            message=f"{type(exc).__name__}: {exc}"[:500],
            field=mapping.field or field,
            retryable=mapping.retryable,
        )
        outcome = CoreOutcome(errors=[error], mode=ctx.mode)
        return self._envelope(
            ctx, outcome, started=started, status=mapping.status, safe_depends=True
        )


def _jsonable(checks: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, check in checks.items():
        dump = getattr(check, "model_dump", None)
        out[str(name)] = dump(mode="json") if callable(dump) else check
    return out
