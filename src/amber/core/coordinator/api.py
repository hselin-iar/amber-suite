"""Coordinator.run(request) -> Envelope; .control(cmd) -> ControlResult; .state(run_id, at_seq).

The coordinator is deterministic code (DOC2-overall §2.4): it sizes the task, builds the plan,
runs it (`scheduler.Scheduler`), routes handoffs, runs follow-up child runs, applies controls and
assembles the package. It is the only writer of `Request.access` (set from the server's auth),
`RunContext.follow_up_parent` and `RunContext.depth` (R10). Adapters come from a `RunWiring`
(the composition root builds one per deployment; tests pass fakes).

A12 seams (`hooks.DeploymentHooks`; `NoDeploymentHooks` keeps A8 behaviour): `admit_run` may
refuse a run before it starts and `admit_node` one node of it, `narrow_access` narrows each
node's access, `run_started` / `run_ended` bracket every run id, `run_facts` stamps
egress/weights/runtime facts on node and package envelopes, `guard_envelope` sees every node and
package envelope before it leaves the coordinator, `refuse_control` refuses a control (PD-9) and
`switch_profile` may take over a switch.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol, cast

from amber.core.agent.budget import BudgetHandle, budget_for
from amber.core.agent.loop import pause_run as pause_agent_units
from amber.core.agent.loop import resume_run as resume_agent_units
from amber.core.contract.base import SCHEMA_VERSION, SpecialistId, TaskSize
from amber.core.contract.decisions import HumanDecision
from amber.core.contract.envelope import Access, Envelope, ErrorItem, Request, SpecialistRef
from amber.core.contract.events import BudgetRemaining
from amber.core.contract.ids import digest26
from amber.core.contract.registries import DecisionKind, ErrorCode
from amber.core.coordinator import sizing
from amber.core.coordinator.assemble import assemble_package
from amber.core.coordinator.controls import (
    CONTROL_ROLE,
    CONTROL_STREAM,
    ControlBook,
    ControlCommand,
    ControlRejected,
    ControlResult,
    capped_budget,
)
from amber.core.coordinator.handoffs import CompletionSources, FollowUp, NoCompletionSources
from amber.core.coordinator.hooks import (
    DeploymentHooks,
    NoDeploymentHooks,
    RunFacts,
    SwitchOutcome,
    apply_facts,
)
from amber.core.coordinator.plans import (
    PLAN_TEMPLATES,
    CycleRejected,
    Node,
    Plan,
    PlanTemplate,
    node_id_for,
)
from amber.core.coordinator.reviewer_trigger import ReviewEffectsStore, resolve_by_human
from amber.core.coordinator.scheduler import (
    LiveRun,
    RequestMemory,
    Scheduler,
    end_run,
    error_item,
)
from amber.core.events.emit import Emitter, EventLog
from amber.core.events.reducer import fold
from amber.core.ports import Clock
from amber.core.specialist import (
    SPECIALISTS,
    BaseSpecialist,
    EventHandle,
    ProfileView,
    RunContext,
    ToolEntry,
)
from amber.core.specialist_answers import answer_error
from amber.core.wiring import RunEvents, UploadRejected

__all__ = [
    "Coordinator",
    "DeploymentHooks",
    "NoDeploymentHooks",
    "ResultAccessDenied",
    "RunFacts",
    "RunWiring",
    "SwitchOutcome",
    "ToolRef",
    "UnknownTarget",
    "UploadRejected",
]


class RunWiring(Protocol):
    """Adapters behind a run (composition root). The coordinator decides every argument of
    `context`; the wiring only supplies the handles (docs, findings, store, llm, verifier, ...)."""

    @property
    def clock(self) -> Clock: ...

    def profile(self, profile_id: str) -> ProfileView: ...

    def scopes(self, request: Request, access: Access) -> frozenset[str]: ...

    def mode(self, specialist_id: str, profile: ProfileView) -> Literal["agentic", "pipeline"]: ...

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
    ) -> RunContext: ...


class ResultAccessDenied(PermissionError):
    """The reader's access is narrower than the access the result was produced under."""


class UnknownTarget(LookupError):
    """No registered specialist / tool / template by that name (servers answer 404)."""


@dataclass(frozen=True)
class ToolRef:
    specialist: SpecialistId
    tool: str
    entry: ToolEntry


def _instantiate(cls: type[BaseSpecialist]) -> BaseSpecialist:
    return cls()


class Coordinator:
    def __init__(
        self,
        wiring: RunWiring,
        *,
        log: EventLog,
        active_profile: str,
        registry: Mapping[str, type[BaseSpecialist]] | None = None,
        completion: CompletionSources | None = None,
        hooks: DeploymentHooks | None = None,
        factory: Any = None,
        review_store: Callable[[frozenset[str]], ReviewEffectsStore] | None = None,
        control_wait_s: float | None = None,
    ) -> None:
        """`review_store(scope_ids)`: the coordinator's writer for review effects (RC-21,
        `ReviewLink.state`); production passes `ReviewLinkRepo` bound to a run guard.
        `control_wait_s`: how long a control waits for the one-at-a-time control lock before it
        is rejected (None waits as long as the holder runs, the A8 behaviour)."""
        if control_wait_s is not None and not control_wait_s > 0:
            raise ValueError(f"control_wait_s must be > 0, got {control_wait_s!r}")
        self.wiring = wiring
        self.log = log
        self.registry: Mapping[str, type[BaseSpecialist]] = (
            registry if registry is not None else SPECIALISTS
        )
        self._active_profile = active_profile
        self._hooks: DeploymentHooks = hooks or NoDeploymentHooks()
        self._scheduler = Scheduler(
            registry=self.registry,
            wiring=wiring,
            completion=completion or NoCompletionSources(),
            factory=factory or _instantiate,
            hooks=self._hooks,
            run_child=self._run_child,
            review_store=review_store,
        )
        self._review_store = review_store
        self._memory: dict[str, RequestMemory] = {}
        self._runs: dict[str, LiveRun] = {}
        self._gate_owner: dict[str, str] = {}
        self._results: dict[str, Envelope] = {}
        self._result_access: dict[str, Access] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._book = ControlBook()
        # One control at a time: a switch awaits the deployment's durable write, and a repeat of
        # its command_id must not write a second one meanwhile.
        self._control_lock = asyncio.Lock()
        self._control_in_flight: str | None = None
        self._control_wait_s = control_wait_s
        self._presets: dict[str, dict[str, Any]] = {}
        self._bg_tasks: set[asyncio.Task[Any]] = set()

    # --- registry views (servers generate routes and MCP tools from these) --------------------

    @property
    def active_profile(self) -> str:
        return self._active_profile

    @property
    def active_runs(self) -> int:
        """Runs not finished yet (top-level runs and follow-up children)."""
        return sum(1 for live in self._runs.values() if not live.finished)

    def tools(self, specialist: str | None = None) -> list[ToolRef]:
        out: list[ToolRef] = []
        for sid, cls in sorted(self.registry.items()):
            if specialist is not None and sid != specialist:
                continue
            for name, entry in sorted(cls.tools.items()):
                out.append(ToolRef(cls.id, name, entry))
        return out

    def resolve(self, specialist: str, tool: str) -> ToolRef:
        """`tool` is the full name (`prefix.verb_object`) or its part after the prefix."""
        cls = self.registry.get(specialist)
        if cls is None:
            raise UnknownTarget(f"no specialist {specialist!r}")
        for name, entry in cls.tools.items():
            if tool in (name, name.split(".", 1)[-1]):
                return ToolRef(cls.id, name, entry)
        raise UnknownTarget(f"{specialist} has no tool {tool!r}")

    def result(self, result_id: str, access: Access | None = None) -> Envelope | None:
        """A stored package (or live node envelope). With `access`, a result produced under
        `price_view` is refused to a reader without it (`ResultAccessDenied`)."""
        env = self._results.get(result_id)
        produced = self._result_access.get(result_id)
        if (
            env is not None
            and access is not None
            and produced is not None
            and produced.price_view
            and not access.price_view
        ):
            raise ResultAccessDenied(f"result {result_id} was produced with price_view")
        if env is not None:
            return env
        for live in self._runs.values():
            for node_env in live.envelopes.values():
                if node_env.result_id == result_id:
                    if access is not None and live.access.price_view and not access.price_view:
                        raise ResultAccessDenied(f"result {result_id} was produced with price_view")
                    return node_env
        loader = getattr(self.wiring, "load_result", None)
        if callable(loader):
            loaded = loader(result_id, access)
            if isinstance(loaded, Envelope):
                return loaded
        return None

    def register_preset(self, case_id: str, *, path: str, body: Mapping[str, Any]) -> None:
        """Register a named preset request template for chat/tool dispatch."""
        self._presets[case_id] = {"path": path, "body": dict(body)}

    def preset_for_docs(self, document_ids: Sequence[str], path: str) -> dict[str, Any] | None:
        """The preset for `path` whose documents include every one of `document_ids`."""
        doc_set = set(document_ids)
        for entry in self._presets.values():
            body = cast(dict[str, Any], entry["body"])
            preset_docs = set(body.get("document_ids") or ())
            if entry["path"] == path and doc_set and doc_set <= preset_docs:
                return body
        return None

    def list_runs(self) -> list[str]:
        seen: list[str] = list(self._runs.keys())
        mem = getattr(self.log, "events", None)
        if isinstance(mem, Mapping):
            for rid in cast(Mapping[str, Any], mem):
                if str(rid) not in seen:
                    seen.append(str(rid))
        store_lister = getattr(self.wiring, "list_run_ids", None)
        if callable(store_lister):
            for rid in cast(Sequence[str], store_lister()):
                if rid not in seen and not rid.startswith("CHAT-"):
                    seen.append(rid)
        return seen

    def result_ids(self, run_id: str) -> list[str]:
        """The results a run has stored, so a question with no finding can still be read."""
        live = self._runs.get(run_id)
        return [env.result_id for env in live.envelopes.values()] if live else []

    def run_meta(self, run_id: str) -> dict[str, Any]:
        live = self._runs.get(run_id)
        if live is None:
            return {"parent_run_id": None, "parent_node_id": None}
        return {
            "parent_run_id": live.parent_run_id,
            "parent_node_id": live.parent_node_id,
        }

    def descendant_run_info(self, root_run_id: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        queue = [root_run_id]
        seen = {root_run_id}
        while queue:
            cur = queue.pop(0)
            live = self._runs.get(cur)
            if live is None:
                continue
            for cid in live.child_coordinator_runs:
                if cid in seen:
                    continue
                seen.add(cid)
                child = self._runs.get(cid)
                if child is None:
                    continue
                tool_name, spec_id = child.entry_route or ("", None)
                out.append(
                    {
                        "run_id": cid,
                        "parent_run_id": child.parent_run_id,
                        "parent_node_id": child.parent_node_id,
                        "specialist": spec_id,
                        "tool": tool_name,
                    }
                )
                queue.append(cid)
        return out

    def llm_gateway(self) -> Any:
        return getattr(self.wiring, "llm", None)

    def list_documents(self) -> list[dict[str, Any]]:
        fn = getattr(self.wiring, "list_documents", None)
        return list(cast(Sequence[dict[str, Any]], fn())) if callable(fn) else []

    async def upload_document(
        self,
        *,
        data: bytes,
        doc_type: str = "auto",
        filename: str | None = None,
        project_id: str = "PRJ-DEMO",
        document_id: str | None = None,
    ) -> dict[str, Any]:
        fn = getattr(self.wiring, "register_upload", None)
        if not callable(fn):
            raise RuntimeError("upload_document requires ProductionRunWiring")
        rec = await cast(Any, fn)(
            data=data,
            doc_type=doc_type,
            filename=filename,
            project_id=project_id,
            document_id=document_id,
        )
        return {
            "document_id": rec.document_id,
            "title": rec.version or rec.document_id,
            "doc_type": rec.doc_type,
            "scope_id": rec.scope_id,
            "pages": int(rec.page_count or 1),
            "original": True,
        }

    def document_text(self, document_id: str) -> str:
        fn = getattr(self.wiring, "document_text", None)
        return str(fn(document_id)) if callable(fn) else ""

    def document_pages(self, document_id: str) -> list[str]:
        fn = getattr(self.wiring, "document_pages", None)
        return list(cast(Sequence[str], fn(document_id))) if callable(fn) else []

    def document_original(self, document_id: str) -> tuple[bytes, str] | None:
        fn = getattr(self.wiring, "read_original", None)
        return cast(tuple[bytes, str] | None, fn(document_id)) if callable(fn) else None

    def document_page_png(
        self,
        document_id: str,
        page_no: int = 1,
        *,
        bbox: tuple[float, float, float, float] | None = None,
        dpi: int | None = None,
        box_1000: tuple[float, float, float, float] | None = None,
    ) -> bytes | None:
        fn = getattr(self.wiring, "render_page_png", None)
        if not callable(fn):
            return None
        extra: dict[str, Any] = {"box_1000": box_1000} if box_1000 is not None else {}
        return cast(bytes | None, fn(document_id, page_no, bbox=bbox, dpi=dpi, **extra))

    def search_page_bbox(
        self, document_id: str, query: str, page_no: int | None = None
    ) -> tuple[int, tuple[float, float, float, float], str, str] | None:
        fn = getattr(self.wiring, "search_page_bbox", None)
        return (
            cast(
                tuple[int, tuple[float, float, float, float], str, str] | None,
                fn(document_id, query, page_no=page_no),
            )
            if callable(fn)
            else None
        )

    def resolve_locator_bbox(
        self, document_id: str, locator: Any, quote: str | None = None
    ) -> tuple[int, tuple[float, float, float, float]] | None:
        fn = getattr(self.wiring, "resolve_locator_bbox", None)
        return (
            cast(
                tuple[int, tuple[float, float, float, float]] | None,
                fn(document_id, locator, quote=quote),
            )
            if callable(fn)
            else None
        )

    def find_frozen_criteria_set(self, project_id: str) -> tuple[str, str] | None:
        fn = getattr(self.wiring, "find_frozen_criteria_set", None)
        return cast(tuple[str, str] | None, fn(project_id)) if callable(fn) else None

    def list_project_finding_ids(self, project_id: str, limit: int = 40) -> list[str]:
        fn = getattr(self.wiring, "list_project_finding_ids", None)
        return list(cast(Sequence[str], fn(project_id, limit=limit))) if callable(fn) else []

    def save_artifact(
        self,
        data: bytes,
        *,
        media_type: str = "image/png",
        document_id: str | None = None,
        project_id: str | None = None,
        run_id: str | None = None,
        price_sensitive: bool = False,
    ) -> str | None:
        fn = getattr(self.wiring, "save_artifact", None)
        if not callable(fn):
            return None
        try:
            return str(
                fn(
                    data,
                    media_type=media_type,
                    document_id=document_id,
                    project_id=project_id,
                    run_id=run_id,
                    price_sensitive=price_sensitive,
                )
            )
        except TypeError:
            return str(fn(data, media_type=media_type))

    def read_artifact(self, artifact_id: str) -> tuple[bytes, str] | None:
        fn = getattr(self.wiring, "read_artifact", None)
        return cast(tuple[bytes, str] | None, fn(artifact_id)) if callable(fn) else None

    def artifact_meta(self, artifact_id: str) -> dict[str, Any] | None:
        fn = getattr(self.wiring, "artifact_meta", None)
        return cast(dict[str, Any] | None, fn(artifact_id)) if callable(fn) else None

    async def answer_open_item(
        self,
        *,
        command_id: str,
        run_id: str,
        open_item_id: str,
        answer: Mapping[str, Any],
        actor: str,
        access: Access | None = None,
    ) -> dict[str, Any]:
        """Record a human answer for an `OpenItem` onto the run's event stream. A stand-in: it
        records the answer and recomputes nothing."""
        live = self._runs.get(run_id)
        events = self.log.list(run_id)
        if live is None and not events:
            return {
                "command_id": command_id,
                "command": "answer_open_item",
                "state": "rejected",
                "reason": f"unknown run {run_id!r}",
                "detail": {},
            }
        known = set(self.state(run_id)["open_items"])
        for env in self._results.values():
            if env.run.run_id == run_id:
                known.update(o.open_item_id for o in env.open_items)
        if open_item_id not in known:
            return {
                "command_id": command_id,
                "command": "answer_open_item",
                "state": "rejected",
                "reason": f"run {run_id!r} has no open item {open_item_id!r}",
                "detail": {},
            }
        item = next(
            (
                item
                for env in self._results.values()
                if env.run.run_id == run_id
                for item in env.open_items
                if item.open_item_id == open_item_id
            ),
            None,
        )
        schema: Any = (
            item.answer_schema
            if item is not None
            else next(
                (
                    event.payload.get("answer_schema")
                    for event in reversed(events)
                    if event.kind == "open_item.created"
                    and event.payload.get("open_item_id") == open_item_id
                ),
                None,
            )
        )
        reason = (
            answer_error(cast(dict[str, Any], schema), dict(answer))
            if isinstance(schema, dict)
            else None
        )
        document_ids = {
            value
            for key, value in answer.items()
            if (key == "document_id" or key.endswith("_document_id")) and isinstance(value, str)
        }
        if document_ids:
            if live is not None:
                scopes: frozenset[str] = self.wiring.scopes(live.request, live.access)
                price_view_ok = live.access.price_view and (
                    access.price_view if access is not None else True
                )
            elif events:
                eff_access = access or Access(roles=["operator"], price_view=False)
                req = Request(
                    schema_version=SCHEMA_VERSION,
                    request_id=events[0].request_id,
                    correlation_id=events[0].correlation_id,
                    caller=actor,
                    project_id=events[0].scope_id,
                    package_id=events[0].scope_id,
                    jurisdiction_profile_id="generic",
                    deployment_profile_id=self._active_profile,
                    task={},
                )
                scopes = self.wiring.scopes(req, eff_access)
                price_view_ok = eff_access.price_view
            else:
                scopes = frozenset()
                price_view_ok = False
            allowed = {
                doc["document_id"]
                for doc in self.list_documents()
                if (doc.get("scope_id") in scopes or doc.get("project_id") in scopes)
                and (
                    price_view_ok
                    or str(doc.get("doc_type") or "").lower()
                    not in {"bid", "quote", "priced_bid", "pricing"}
                )
            }
            if not document_ids <= allowed:
                reason = "Choose a document available within this run's scope."
        if self.state(run_id)["open_items"].get(open_item_id, {}).get("state") == "answered":
            reason = "This item already has a recorded answer."
        if reason:
            return {
                "command_id": command_id,
                "command": "answer_open_item",
                "state": "rejected",
                "reason": reason,
                "detail": {},
            }
        decision_id = "DEC-" + digest26([command_id, run_id, open_item_id])
        req_id = (
            live.request.request_id
            if live is not None
            else (events[0].request_id if events else command_id)
        )
        corr_id = (
            live.request.correlation_id
            if live is not None
            else (events[0].correlation_id if events else command_id)
        )
        scope_id = (
            live.request.project_id
            if live is not None
            else (events[0].scope_id if events else "system")
        )
        emitter = Emitter.for_run(
            self.log,
            run_id=run_id,
            request_id=req_id,
            correlation_id=corr_id,
            scope_id=scope_id,
            clock=self.wiring.clock,
            actor=actor,
        )
        emitter.emit(
            "open_item.answered",
            {"open_item_id": open_item_id, "decision_id": decision_id, "answer": dict(answer)},
        )
        return {
            "command_id": command_id,
            "command": "answer_open_item",
            "state": "applied",
            "reason": None,
            "detail": {
                "decision_id": decision_id,
                "open_item_id": open_item_id,
                "recomputed": False,
            },
        }

    async def start_run(
        self,
        request: Request,
        *,
        access: Access,
        tool: str,
        specialist: str | None = None,
        turn_budget: BudgetHandle | None = None,
    ) -> tuple[str, asyncio.Task[Envelope]]:
        """Launch `run(...)` asynchronously and return `(run_id, task)` as soon as it starts."""
        template = PLAN_TEMPLATES.get(tool) if specialist is None else None
        if template is None:
            self.resolve(specialist or "", tool)
        memory = self._memory.get(request.request_id)
        next_calls = (memory.calls + 1) if memory is not None else 1
        expected_run_id = "RUN-" + digest26([request.request_id, "coordinator", next_calls])
        task = asyncio.create_task(
            self.run(
                request, access=access, tool=tool, specialist=specialist, turn_budget=turn_budget
            )
        )
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)
        try:
            for _ in range(200):
                if expected_run_id in self._runs or task.done():
                    break
                await asyncio.sleep(0.01)
        except asyncio.CancelledError:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            raise
        return expected_run_id, task

    def state(self, run_id: str, at_seq: int | None = None) -> dict[str, Any]:
        return fold(self.log.list(run_id), run_id=run_id, at_seq=at_seq)

    def live(self, run_id: str) -> LiveRun | None:
        return self._runs.get(run_id)

    async def continue_handoff(self, handoff_id: str, *, actor: str, access: Access) -> Envelope:
        """Replay the root request after an operator releases a finished run's gate."""
        gate_run = self._gate_run(handoff_id)
        if gate_run is None:
            raise KeyError(handoff_id)
        root = gate_run
        while root.parent_run_id is not None:
            root = self._runs[root.parent_run_id]
        if root.request.caller != actor or root.access != access:
            raise ResultAccessDenied(
                "Continuing a handoff requires the original caller and access."
            )
        if not gate_run.finished or gate_run.memory.verdicts.get(handoff_id) != "released":
            raise ValueError("The finished run must have a released handoff.")
        if root.entry_route is None:
            raise KeyError(handoff_id)
        tool, specialist = root.entry_route
        return await self.run(root.request, access=access, tool=tool, specialist=specialist)

    # --- running -------------------------------------------------------------------------------

    async def run(
        self,
        request: Request,
        *,
        access: Access,
        tool: str,
        specialist: str | None = None,
        turn_budget: BudgetHandle | None = None,
    ) -> Envelope:
        """Run one tool (`specialist` given) or a plan template (`suite.assess_package`).
        `access` comes from the server's auth; whatever the caller put in `request.access` is
        overwritten here."""
        template = PLAN_TEMPLATES.get(tool) if specialist is None else None
        if template is None:
            ref = self.resolve(specialist or "", tool)
            entry_specialist, entry_tool, entry = ref.specialist, ref.tool, ref.entry
        else:
            first = template.nodes[0]
            entry_specialist, entry_tool, entry = first.specialist, first.tool, None
        request = request.model_copy(update={"access": access})
        # One call per request_id at a time: a retry waits and then replays from the ledger.
        async with self._locks.setdefault(request.request_id, asyncio.Lock()):
            return await self._run_locked(
                request, access, template, entry_specialist, entry_tool, entry, turn_budget
            )

    async def _run_locked(
        self,
        request: Request,
        access: Access,
        template: PlanTemplate | None,
        entry_specialist: SpecialistId,
        entry_tool: str,
        entry: ToolEntry | None,
        turn_budget: BudgetHandle | None,
    ) -> Envelope:
        memory = self._memory.setdefault(request.request_id, RequestMemory())
        memory.calls += 1
        profile = self.wiring.profile(self._active_profile)
        size = sizing.size(request, tool=entry_tool, entry=entry, template=template)
        live = self._live_run(
            request,
            access=access,
            profile=profile,
            size=size,
            memory=memory,
            run_id="RUN-" + digest26([request.request_id, "coordinator", memory.calls]),
            turn_budget=turn_budget,
        )
        live.entry_route = (
            (entry_tool, entry_specialist) if template is None else (template.name, None)
        )
        errors: list[ErrorItem] = []
        if request.deployment_profile_id != profile.id:
            errors.append(
                ErrorItem(
                    code=ErrorCode.POLICY_BLOCKED,
                    message=(
                        f"request names profile {request.deployment_profile_id!r}; the active "
                        f"profile is {profile.id!r} (switch_profile changes it for new runs)"
                    ),
                    field="/deployment_profile_id",
                    retryable=False,
                )
            )
        if template is not None:
            for t in template.nodes:
                cls = self.registry.get(t.specialist)
                if cls is None or t.tool not in cls.tools:
                    errors.append(
                        ErrorItem(
                            code=ErrorCode.SCHEMA_INVALID,
                            message=f"{template.name} needs {t.tool}, which is not registered",
                            field=None,
                            retryable=False,
                        )
                    )
        refused = self._hooks.admit_run(
            request, profile, live.run_id, entry_specialist=entry_specialist
        )
        if refused is not None:
            errors.append(refused)
        try:
            plan = (
                template.build(request)
                if template is not None
                else _single(entry_specialist, entry_tool, request.task)
            )
        except CycleRejected as exc:
            errors.append(error_item(exc))
            plan = Plan()
        live.plan = plan
        return await self._execute(live, entry_specialist, errors)

    async def _run_child(self, parent: LiveRun, node: Node, decision: FollowUp) -> Envelope:
        """A follow-up child run: new request and correlation ids, depth 1, the parent
        specialist as `follow_up_parent` and `request.caller` (R10)."""
        entry = parent.memory.ledger.get(decision.handoff_id)
        source = entry.source_specialist if entry is not None else None
        if source is None:
            raise RuntimeError(f"follow-up {decision.handoff_id} has no ledger entry")
        child_request = parent.request.model_copy(
            update={
                "request_id": "REQ-" + digest26([parent.request.request_id, decision.handoff_id]),
                "correlation_id": "COR-"
                + digest26([parent.request.correlation_id, decision.handoff_id]),
                "caller": source,
                "task": dict(decision.task),
                "options": parent.request.options.model_copy(update={"size_hint": None}),
            }
        )
        ref = self.resolve(decision.target, decision.tool)
        memory = self._memory.setdefault(child_request.request_id, RequestMemory())
        memory.calls += 1
        live = self._live_run(
            child_request,
            access=parent.access,
            profile=parent.profile,
            size=sizing.size(child_request, tool=ref.tool, entry=ref.entry),
            memory=memory,
            run_id="RUN-" + digest26([child_request.request_id, "coordinator", memory.calls]),
            depth=1,
            parent_run_id=parent.run_id,
            parent_node_id=node.node_id,
            follow_up_parent=source,
            root_request_id=parent.root_request_id,
            turn_budget=parent.turn_budget,
        )
        live.entry_route = (ref.tool, ref.specialist)
        live.plan = _single(ref.specialist, ref.tool, child_request.task)
        parent.child_coordinator_runs.append(live.run_id)
        # A child starts later than its parent was admitted: admit it like a top-level run.
        refused = self._hooks.admit_run(
            child_request, live.profile, live.run_id, entry_specialist=ref.specialist
        )
        env = await self._execute(live, ref.specialist, [refused] if refused is not None else [])
        parent.child_runs.extend(live.fact_runs)
        return env

    def _live_run(
        self,
        request: Request,
        *,
        access: Access,
        profile: ProfileView,
        size: TaskSize,
        memory: RequestMemory,
        run_id: str,
        depth: int = 0,
        parent_run_id: str | None = None,
        parent_node_id: str | None = None,
        follow_up_parent: SpecialistId | None = None,
        root_request_id: str | None = None,
        turn_budget: BudgetHandle | None = None,
    ) -> LiveRun:
        try:
            scopes = sorted(self.wiring.scopes(request, access))
        except Exception:
            scopes = []
        emitter = Emitter.for_run(
            self.log,
            run_id=run_id,
            request_id=request.request_id,
            correlation_id=request.correlation_id,
            scope_id=scopes[0] if scopes else request.project_id,
            clock=self.wiring.clock,
            parent_run_id=parent_run_id,
        )
        live = LiveRun(
            run_id=run_id,
            request=request,
            access=access,
            profile=profile,
            size=size,
            caps=budget_for(size, profile.max_budgets),
            emitter=emitter,
            memory=memory,
            depth=depth,
            parent_run_id=parent_run_id,
            parent_node_id=parent_node_id,
            follow_up_parent=follow_up_parent,
            root_request_id=root_request_id or request.request_id,
            turn_budget=turn_budget,
        )
        self._runs[run_id] = live
        return live

    async def _execute(
        self, live: LiveRun, entry_specialist: SpecialistId, errors: list[ErrorItem]
    ) -> Envelope:
        clock = self.wiring.clock
        live.started_at = clock.now()
        live.notes.errors.extend(errors)
        mode = self.wiring.mode(entry_specialist, live.profile)
        if not errors:
            self._scheduler.plan_event(live)
            live.emitter.emit(
                "run.started",
                {
                    "deployment_profile_id": live.profile.id,
                    "profile_hash": live.profile.hash,
                    "mode": mode,
                    **(
                        {"parent_node_id": live.parent_node_id}
                        if live.parent_node_id is not None
                        else {}
                    ),
                },
            )
            self._hooks.run_started(
                live.run_id, live.request, RunEvents(live.emitter.context, live.emitter.writer())
            )
            live.hook_runs.insert(0, live.run_id)
            try:
                await self._scheduler.execute(live)
            except Exception as exc:
                live.notes.errors.append(error_item(exc))
            finally:
                await end_run(self._hooks, live, live.run_id)
        envelopes = [live.envelopes[n] for n in live.plan.nodes if n in live.envelopes]
        cls = self.registry.get(entry_specialist)
        package = assemble_package(
            live.request,
            envelopes,
            live.notes,
            run_id=live.run_id,
            entry=SpecialistRef(
                id=entry_specialist, version=cls.version if cls is not None else "n/a"
            ),
            profile_hash=live.profile.hash,
            mode=mode,
            started=live.started_at,
            now=clock.now(),
        )
        # Replayed nodes were not started this call: their envelopes still name their run ids.
        # A child's node runs are named only by the child, so it hands its ids up.
        live.fact_runs = list(
            dict.fromkeys([*live.hook_runs, *(e.run.run_id for e in envelopes), *live.child_runs])
        )
        package = apply_facts(package, self._hooks.run_facts(live.fact_runs))
        package = self._hooks.guard_envelope(package, live.profile)
        for gate in live.gates.values():
            if gate.verdict is None:
                self._gate_owner[gate.handoff_id] = live.request.request_id
        live.finished, live.status = True, package.status
        live.emitter.emit("run.finished", {"status": package.status})
        self._results[package.result_id] = package
        self._result_access[package.result_id] = live.access
        return package

    # --- review challenges (DOC3-reviewer_challenger §P.3.6, RC-21) ----------------------------

    async def resolve_review_challenge(
        self, decision: HumanDecision, *, scope_ids: frozenset[str]
    ) -> bool:
        """A person answered a REVIEW_CHALLENGE. The decision must be kind dispute_resolution,
        decided by a `human:` actor, about exactly one review link (`subject_ref` =
        `<review_finding_id>#<target_finding_id>`); anything else is refused. `scope_ids` are
        the decider's authorised scopes: the repo checks the stored link's own scope against
        them (ScopeViolation otherwise). The link becomes `resolved_by_human`, the target's
        dispute `resolved` once no link stays open, and `decision.recorded` +
        `finding.recomputed` are emitted. False, writing and emitting nothing, when the link
        already left `open`."""
        if decision.kind != DecisionKind.DISPUTE_RESOLUTION:
            raise ValueError(f"decision {decision.decision_id} is {decision.kind}, not a dispute")
        if not decision.decided_by.startswith("human:"):
            raise PermissionError(f"{decision.decided_by!r}: only a person resolves a challenge")
        review_finding_id, sep, target_finding_id = decision.subject_ref.partition("#")
        if not sep or not review_finding_id or not target_finding_id:
            raise ValueError(f"subject {decision.subject_ref!r} is not a review link")
        if self._review_store is None:
            raise RuntimeError("no review store wired: a review challenge cannot be resolved")
        store = self._review_store(scope_ids)
        row = next(
            (r for r in store.links(target_finding_id) if r.review_finding_id == review_finding_id),
            None,
        )
        if row is None:
            raise ValueError(f"no review link {decision.subject_ref!r}")
        if not await resolve_by_human(
            store, target_finding_id, review_finding_id=review_finding_id
        ):
            return False
        emitter = Emitter.for_run(
            self.log,
            run_id=CONTROL_STREAM,
            request_id=decision.decision_id,
            correlation_id=row.correlation_id,
            scope_id="system",
            clock=self.wiring.clock,
            actor=decision.decided_by,
        )
        emitter.emit(
            "decision.recorded",
            {"decision_id": decision.decision_id, "kind": DecisionKind.DISPUTE_RESOLUTION.value},
        )
        # the target's output is unchanged (only its dispute state moved): early cutoff
        emitter.emit(
            "finding.recomputed",
            {
                "finding_id": target_finding_id,
                "output_hash_before": row.target_output_hash,
                "output_hash_after": row.target_output_hash,
                "early_cutoff": True,
            },
        )
        return True

    # --- controls ------------------------------------------------------------------------------

    async def control(
        self, cmd: ControlCommand, *, actor: str, roles: Sequence[str]
    ) -> ControlResult:
        """A control that cannot take the control lock within `control_wait_s` (a stuck switch
        holds it) is rejected and not recorded, so the same command_id can be sent again; the
        holder keeps the lock."""
        try:
            await asyncio.wait_for(self._control_lock.acquire(), timeout=self._control_wait_s)
        except TimeoutError:
            return self._lock_timeout(cmd, actor)
        self._control_in_flight = cmd.command_id
        try:
            return await self._control(cmd, actor=actor, roles=roles)
        finally:
            self._control_in_flight = None
            self._control_lock.release()

    def _lock_timeout(self, cmd: ControlCommand, actor: str) -> ControlResult:
        if cmd.command_id == self._control_in_flight:
            # a resend of the holder's own command: it may still apply, so announce nothing
            return ControlResult(
                command_id=cmd.command_id,
                command=cmd.command,
                state="rejected",
                reason="this command is still being applied; watch its control events",
            )
        reason = (
            f"another control holds the control lock after {self._control_wait_s} s; "
            "nothing was applied, send the command again"
        )
        emitter = self._control_emitter(cmd, actor)
        emitter.emit(
            "control.requested",
            {"command_id": cmd.command_id, "command": cmd.command, "args": cmd.args},
        )
        emitter.emit(
            "control.rejected",
            {"command_id": cmd.command_id, "command": cmd.command, "reason": reason},
        )
        return ControlResult(
            command_id=cmd.command_id, command=cmd.command, state="rejected", reason=reason
        )

    async def _control(
        self, cmd: ControlCommand, *, actor: str, roles: Sequence[str]
    ) -> ControlResult:
        prior = self._book.seen(cmd.command_id)
        if prior is not None:
            return prior
        emitter = self._control_emitter(cmd, actor)
        allowed = CONTROL_ROLE in roles
        emitter.emit(
            "control.requested",
            {"command_id": cmd.command_id, "command": cmd.command, "args": cmd.args},
        )
        try:
            if not allowed:
                raise ControlRejected(f"{cmd.command} needs the {CONTROL_ROLE!r} role")
            refusal = self._hooks.refuse_control(cmd, actor)
            if refusal is not None:
                raise ControlRejected(refusal)
            try:
                detail = await self._apply(cmd, emitter, actor)
            except (ValueError, TypeError, KeyError) as exc:
                raise ControlRejected(f"invalid {cmd.command}: {exc}") from exc
            result = ControlResult(
                command_id=cmd.command_id, command=cmd.command, state="applied", detail=detail
            )
            emitter.emit(
                "control.applied",
                {"command_id": cmd.command_id, "command": cmd.command, "detail": detail},
            )
        except ControlRejected as exc:
            result = ControlResult(
                command_id=cmd.command_id, command=cmd.command, state="rejected", reason=str(exc)
            )
            emitter.emit(
                "control.rejected",
                {"command_id": cmd.command_id, "command": cmd.command, "reason": str(exc)},
            )
        if not allowed:
            # A refused caller cannot claim the command_id for the operator's later command.
            return result
        return self._book.record(result)

    def _control_emitter(self, cmd: ControlCommand, actor: str) -> Emitter:
        live = self._runs.get(cmd.run_id or "")
        hid = cmd.args.get("handoff_id")
        if live is None and isinstance(hid, str):
            live = self._gate_run(hid)
        if live is not None:
            return live.emitter.child(actor=actor, span=cmd.command_id)
        return Emitter.for_run(
            self.log,
            run_id=CONTROL_STREAM,
            request_id=cmd.command_id,
            correlation_id=cmd.command_id,
            scope_id="system",
            clock=self.wiring.clock,
            actor=actor,
        )

    async def _apply(self, cmd: ControlCommand, emitter: Emitter, actor: str) -> dict[str, Any]:
        if cmd.command == "switch_profile":
            return await self._switch_profile(cmd.args, actor)
        if cmd.command in ("approve_handoff", "deny_handoff"):
            return self._verdict(cmd)
        live = self._runs.get(cmd.run_id or "")
        if live is None:
            raise ControlRejected(f"no run {cmd.run_id!r}")
        if live.finished:
            raise ControlRejected(f"run {live.run_id} has finished ({live.status})")
        if cmd.command == "pause_run":
            if live.paused:
                return {"paused": True, "changed": False}
            for run in self._family(live):
                if not run.paused:
                    run.resumed.clear()
                    for run_id in run.node_runs.values():
                        pause_agent_units(run_id)
                    run.emitter.emit("run.paused", {})
            return {"paused": True, "changed": True}
        if cmd.command == "resume_run":
            if not live.paused:
                return {"paused": False, "changed": False}
            for run in self._family(live):
                if run.paused:
                    run.resumed.set()
                    for run_id in run.node_runs.values():
                        resume_agent_units(run_id)
                    run.emitter.emit("run.resumed", {})
                    run.wake.set()
            return {"paused": False, "changed": True}
        # set_budget: the run and its live follow-up children, each capped at its own size
        detail: dict[str, Any] = {}
        for run in self._family(live):
            new, capped = capped_budget(
                cmd.args, current=run.caps, profile=run.profile, size=run.size
            )
            run.caps = new
            if run.budgets:
                for handle in run.budgets.values():
                    handle.set_budget(new)
            else:
                run.emitter.emit(
                    "budget.changed",
                    {
                        "budget_remaining": BudgetRemaining(
                            tools=new.tools, tokens=new.tokens, cost=new.cost
                        ).model_dump(mode="json")
                    },
                )
            if run is live:
                detail = {"tools": new.tools, "tokens": new.tokens, "capped": capped}
        return detail

    def _gate_run(self, hid: str) -> LiveRun | None:
        """The (latest) run that holds or held the gate for this handoff."""
        found: LiveRun | None = None
        for live in self._runs.values():
            if hid in live.gates:
                found = live
        return found

    def _family(self, live: LiveRun) -> list[LiveRun]:
        """The run and its unfinished follow-up children (controls reach both)."""
        return [live] + [
            r for r in self._runs.values() if r.parent_run_id == live.run_id and not r.finished
        ]

    def _verdict(self, cmd: ControlCommand) -> dict[str, Any]:
        hid = cmd.args.get("handoff_id")
        if not isinstance(hid, str):
            raise ControlRejected(f"{cmd.command} needs args.handoff_id")
        verdict: Literal["released", "denied"] = (
            "released" if cmd.command == "approve_handoff" else "denied"
        )
        for live in self._runs.values():
            gate = live.gates.get(hid)
            if gate is not None and not live.finished:
                if (
                    gate.verdict is None
                    and gate.release_at is not None
                    and asyncio.get_running_loop().time() >= gate.release_at
                ):
                    gate.verdict = "released"
                    gate.decision_source = "automatic"
                    live.memory.verdicts[hid] = "released"
                    live.memory.verdict_sources[hid] = "automatic"
                    live.wake.set()
                if gate.verdict is not None:
                    src = gate.decision_source or live.memory.verdict_sources.get(hid)
                    suffix = f" ({src})" if src else ""
                    raise ControlRejected(f"handoff {hid} is already {gate.verdict}{suffix}")
                gate.verdict = verdict
                gate.decision_source = "operator"
                live.memory.verdicts[hid] = verdict
                live.memory.verdict_sources[hid] = "operator"
                live.wake.set()
                return {
                    "handoff_id": hid,
                    "verdict": verdict,
                    "decision_source": "operator",
                    "live": True,
                }
        owner = self._gate_owner.get(hid)
        if owner is None:
            raise ControlRejected(f"no pending handoff {hid!r}")
        memory = self._memory[owner]
        if hid in memory.verdicts:
            raise ControlRejected(f"handoff {hid} is already {memory.verdicts[hid]}")
        memory.verdicts[hid] = verdict
        memory.verdict_sources[hid] = "operator"
        return {
            "handoff_id": hid,
            "verdict": verdict,
            "decision_source": "operator",
            "live": False,
            "request_id": owner,
        }

    async def _switch_profile(self, args: Mapping[str, Any], actor: str) -> dict[str, Any]:
        """The deployment may take the switch over (e.g. a host restart): its refusal rejects,
        its detail is returned and the in-process active profile stays as it is."""
        outcome: SwitchOutcome | None = await self._hooks.switch_profile(args, actor)
        if outcome is not None:
            if outcome.refusal is not None:
                raise ControlRejected(outcome.refusal)
            return dict(outcome.detail or {})
        target = args.get("profile_id")
        if not isinstance(target, str):
            raise ControlRejected("switch_profile needs args.profile_id")
        try:
            new = self.wiring.profile(target)
        except KeyError as exc:
            raise ControlRejected(f"unknown profile {target!r}") from exc
        current = self.wiring.profile(self._active_profile)
        words = f"SWITCH {target}"
        if current.kind == "private" and new.kind != "private" and args.get("confirm") != words:
            raise ControlRejected(f"leaving the private profile needs the typed words {words!r}")
        previous, self._active_profile = self._active_profile, target
        return {"from": previous, "to": target, "applies_to": "new runs"}


def _single(specialist: SpecialistId, tool: str, task: Mapping[str, Any]) -> Plan:
    plan = Plan()
    plan.add(Node(node_id_for(specialist, tool, task), specialist, tool, dict(task)))
    return plan
