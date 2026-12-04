"""Coordinator test harness: toy specialists under real ids and a fake RunWiring (DOC4 A8).

`toy(specialist_id, handoffs=...)` makes a ToySpecialist subclass registered under that id with
one tool `<prefix>.read_value`; its `post_core` appends the given handoff requests, and an
optional `hold` event keeps its code step in flight until the test releases it. Nothing is
registered globally: each test builds its own registry.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, ClassVar, Literal

from amber.core.agent.budget import BudgetHandle
from amber.core.agent.pipeline import CoreOutcome, PipelineSpec, Step, UnitState
from amber.core.contract.base import SCHEMA_VERSION, SpecialistId, TaskSize
from amber.core.contract.envelope import Access, HandoffRequest, Options, Request
from amber.core.coordinator import Coordinator
from amber.core.coordinator.handoffs import CompletionSources
from amber.core.coordinator.reviewer_trigger import ReviewEffectsStore
from amber.core.events import MemoryEventLog
from amber.core.llm import LLMGateway, load_models
from amber.core.specialist import (
    BaseSpecialist,
    BudgetCaps,
    EventHandle,
    ProfileView,
    RunContext,
    ToolEntry,
)
from amber.core.wiring import (
    CONFIG_ROOT,
    RunBlobs,
    build_run_context,
    load_jurisdiction,
    load_rulepack,
)
from tests.fakes import FakeBlobStore, FakeClock
from tests.integration.toy.toy import (
    DOC_A,
    DOC_B,
    PIPELINE,
    SCOPE_A,
    SCOPE_B,
    FakeDocs,
    FakeVerifier,
    NoFindings,
    NoRegistries,
    NoStore,
    ToySpecialist,
    ToyTask,
)

OPERATOR = Access(roles=["operator", "estimator"], price_view=False)
PREFIX: dict[str, str] = {
    "bid_leveling": "bid_leveling",
    "spec_submittal_compliance": "compliance",
    "schedule_delivery_risk": "schedule_risk",
    "product_discovery": "product_discovery",
    "lead_time_prediction": "lead_time",
    "reviewer_challenger": "reviewer",
    "vendor_prequalification": "prequal",
    "vendor_discovery": "vendor_discovery",
}


def tool_of(specialist: str) -> str:
    return f"{PREFIX[specialist]}.read_value"


def handoff(
    target: SpecialistId,
    *,
    mode: Literal["same_run", "follow_up"] = "same_run",
    reason: str = "BL-HO-1",
    label: str = "x",
) -> HandoffRequest:
    return HandoffRequest(
        target_specialist=target,
        tool=tool_of(target),
        task={"label": label},
        reason_code=reason,
        finding_ids=[],
        mode=mode,
    )


class ChainToy(ToySpecialist):
    """What every toy made by `toy()` carries at class level."""

    emitted: ClassVar[Sequence[HandoffRequest]] = ()
    contexts: ClassVar[list[RunContext]]
    in_flight: ClassVar[asyncio.Event]


def toy(
    specialist_id: SpecialistId,
    *,
    handoffs: Sequence[HandoffRequest] = (),
    hold: asyncio.Event | None = None,
    size_default: TaskSize = "small",
    tool: str | None = None,
) -> type[ChainToy]:
    tool = tool or tool_of(specialist_id)
    held = asyncio.Event()

    async def hold_step(ctx: RunContext, state: UnitState) -> None:
        held.set()
        if hold is not None:
            await hold.wait()

    steps = PIPELINE.steps if hold is None else (*PIPELINE.steps, Step("hold", hold_step))

    class Toy(ChainToy):
        id: ClassVar[SpecialistId] = specialist_id
        tools: ClassVar[Mapping[str, ToolEntry]] = {
            tool: ToolEntry(ToyTask, ("toy_value",), size_default, f"Read a value ({tool}).")
        }
        emitted: ClassVar[Sequence[HandoffRequest]] = tuple(handoffs)
        contexts: ClassVar[list[RunContext]] = []
        in_flight: ClassVar[asyncio.Event] = held

        def pipeline(self, tool: str) -> PipelineSpec:
            return PipelineSpec(steps=steps)

        async def post_core(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> CoreOutcome:
            type(self).contexts.append(ctx)
            outcome.handoff_requests.extend(type(self).emitted)
            return await super().post_core(tool, outcome, ctx)

    Toy.__name__ = f"Toy_{specialist_id}"
    return Toy


def profile(
    *,
    pid: str = "cloud",
    kind: Literal["cloud", "hybrid", "private"] = "cloud",
    gate: Literal["auto", "operator"] = "auto",
    tools: Mapping[TaskSize, int] | None = None,
) -> ProfileView:
    tools = tools or {"small": 10, "medium": 30, "large": 80}
    return ProfileView(
        id=pid,
        hash=(pid[:1] * 64),
        kind=kind,
        version=1,
        location_policy="LOCAL_ONLY" if kind == "private" else "CLOUD_ALLOWED",
        web_mode="OFFLINE_SNAPSHOT",
        max_budgets={
            s: BudgetCaps(tools=n, tokens=10_000 * n, wall_ms=600_000) for s, n in tools.items()
        },
        handoff_gate=gate,
        max_parallel_units=4,
    )


def request(
    *,
    request_id: str = "REQ-1",
    task: dict[str, Any] | None = None,
    size_hint: TaskSize | None = None,
    deployment_profile_id: str = "cloud",
    access: Access | None = None,
) -> Request:
    return Request(
        schema_version=SCHEMA_VERSION,
        request_id=request_id,
        correlation_id="COR-1",
        caller="amber",
        project_id="P-1",
        package_id=None,
        document_ids=[DOC_A, DOC_B],
        jurisdiction_profile_id="private_us_conservative",
        deployment_profile_id=deployment_profile_id,
        task=task if task is not None else {"label": "x"},
        options=Options(size_hint=size_hint),
        access=access,
    )


@dataclass
class ToyWiring:
    profiles: dict[str, ProfileView] = field(
        default_factory=lambda: {
            "cloud": profile(),
            "private": profile(pid="private", kind="private"),
        }
    )
    clock: FakeClock = field(default_factory=FakeClock)
    blobs: FakeBlobStore = field(default_factory=FakeBlobStore)
    run_mode: Literal["agentic", "pipeline"] = "pipeline"

    def profile(self, profile_id: str) -> ProfileView:
        return self.profiles[profile_id]

    def scopes(self, request: Request, access: Access) -> frozenset[str]:
        return frozenset({SCOPE_A, SCOPE_B})

    def mode(self, specialist_id: str, profile: ProfileView) -> Literal["agentic", "pipeline"]:
        return self.run_mode

    def context(
        self,
        *,
        request: Request,
        specialist_id: SpecialistId,
        tool: str,
        size: TaskSize,
        mode: Literal["agentic", "pipeline"],
        access: Access,
        scope_ids: frozenset[str],
        profile: ProfileView,
        run_id: str,
        events: EventHandle,
        budget: BudgetHandle,
        follow_up_parent: SpecialistId | None,
        depth: int,
    ) -> RunContext:
        texts = {
            DOC_A: (SCOPE_A, "Switchgear rated 480 V, 3 phase."),
            DOC_B: (SCOPE_B, "Generator rated 480 V standby."),
        }
        return build_run_context(
            request=request,
            specialist_id=specialist_id,
            tool=tool,
            size=size,
            mode=mode,
            access=access,
            scope_ids=scope_ids,
            profile=profile,
            jurisdiction=load_jurisdiction("private_us_conservative"),
            rulepack=load_rulepack("reviewer"),
            clock=self.clock,
            llm=LLMGateway(load_models(CONFIG_ROOT / "models.yaml"), "cloud"),
            docs=FakeDocs(scope_ids, texts),
            findings=NoFindings(),
            store=NoStore(),
            registries=NoRegistries(),
            events=events,
            blobs=RunBlobs(self.blobs, SCOPE_A),
            verifier=FakeVerifier(),
            budget=budget,
            run_id=run_id,
            follow_up_parent=follow_up_parent,
            depth=depth,
        )


@dataclass
class Completion:
    hashes: dict[str, str] = field(default_factory=lambda: {})

    def criteria_set_hash(self, criteria_set_id: str) -> str | None:
        return self.hashes.get(criteria_set_id)


def coordinator(
    *specialists: type[BaseSpecialist],
    wiring: ToyWiring | None = None,
    completion: CompletionSources | None = None,
    active_profile: str = "cloud",
    review_store: Callable[[frozenset[str]], ReviewEffectsStore] | None = None,
) -> tuple[Coordinator, MemoryEventLog]:
    log = MemoryEventLog()
    coord = Coordinator(
        wiring or ToyWiring(),
        log=log,
        active_profile=active_profile,
        registry={s.id: s for s in specialists},
        completion=completion,
        review_store=review_store,
    )
    return coord, log


def kinds(log: MemoryEventLog, run_id: str) -> list[str]:
    return [e.kind for e in log.list(run_id)]
