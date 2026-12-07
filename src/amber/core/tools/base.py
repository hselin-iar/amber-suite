"""`Tool[Args, Result]` and `ToolSet` (DOC3-overall §3.6; CR-DOC3-vendor_discovery-02).

A tool is read-only and scope-locked: it reads only through the run context's handles, which are
scope-checked, and its arguments are IDs (never text taken from a document). Every call through a
`ToolSet` charges one tool call to `ctx.budget` and emits `tool.started` / `tool.call` with a
`call_id`. The result is kept as a TraceBlob unless the tool sets `transient_result`, in which case
only `{sha256, count}` of the result is stored (vendor_discovery CR-02: search results whose terms
forbid storage).
"""

from __future__ import annotations

import hashlib
import time
from abc import ABC, abstractmethod
from collections.abc import Iterator, Mapping
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any, ClassVar

from pydantic import BaseModel, ValidationError

from amber.core.contract.evidence import Evidence
from amber.core.contract.ids import canonical_json, digest26
from amber.core.contract.registries import DataClass
from amber.core.evidence.errors import ScopeViolation

if TYPE_CHECKING:
    from amber.core.specialist import RunContext

__all__ = [
    "BudgetExhausted",
    "Tool",
    "ToolArgsInvalid",
    "ToolSet",
    "attach_tool_image",
    "evidence_ledger",
    "record_evidence",
    "run_evidence",
    "tool_image_buffer",
]

_LEDGER: ContextVar[dict[str, Evidence] | None] = ContextVar("amber_unit_evidence", default=None)
_IMAGES: ContextVar[list[tuple[str, str]] | None] = ContextVar("amber_unit_images", default=None)


def tool_image_buffer(images: list[tuple[str, str]]) -> object:
    """Bind the multimodal image attachment list for the active agent unit."""
    return _IMAGES.set(images)


def has_tool_image_buffer() -> bool:
    return _IMAGES.get() is not None


def attach_tool_image(data_url: str, caption: str) -> None:
    """Queue an inline image attachment (`(data_url, caption)`) for the model's next turn."""
    buf = _IMAGES.get()
    if buf is not None:
        buf.append((data_url, caption))


def evidence_ledger(ledger: dict[str, Evidence]) -> object:
    """Bind the evidence ledger of the current unit (the runners call this once per unit task;
    each asyncio task has its own context, so a unit never sees a sibling's evidence)."""
    return _LEDGER.set(ledger)


def record_evidence(evidence: Evidence) -> None:
    """Keep pass-1 evidence for this unit (the `cite` tool and pipeline code steps)."""
    ledger = _LEDGER.get()
    if ledger is None:
        raise RuntimeError("no unit evidence ledger is bound (call inside a runner)")
    ledger[evidence.evidence_id] = evidence


def run_evidence(evidence_id: str) -> Evidence:
    """Evidence cited earlier in this unit, by id."""
    ledger = _LEDGER.get()
    if ledger is None or evidence_id not in ledger:
        raise KeyError(f"evidence {evidence_id!r} was not cited in this unit")
    return ledger[evidence_id]


class BudgetExhausted(Exception):
    """A tool call on an exhausted budget; the runners turn it into a `partial` unit."""


class ToolArgsInvalid(ValueError):
    """The arguments do not validate against the tool's Args model."""


class Tool[ArgsT: BaseModel, ResultT: BaseModel](ABC):
    """One agent-visible, read-only tool. Subclasses set the class attributes and `run`."""

    name: ClassVar[str]
    description: ClassVar[str]
    args_model: ClassVar[type[BaseModel]]
    result_model: ClassVar[type[BaseModel]]
    read_only: ClassVar[bool] = True
    transient_result: ClassVar[bool] = False
    """True: the result is used in-run but never stored; the trace keeps `{sha256, count}` only."""
    result_data_class: ClassVar[DataClass] = DataClass.INTERNAL

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        if not cls.__dict__.get("read_only", True):
            raise TypeError(f"{cls.__name__}: tools are read-only (DOC3-overall §3.6)")

    @abstractmethod
    async def run(self, args: ArgsT, ctx: RunContext) -> ResultT: ...

    def parse_args(self, raw: Mapping[str, Any] | BaseModel) -> ArgsT:
        if isinstance(raw, self.args_model):
            return raw  # type: ignore[return-value]
        data = raw.model_dump() if isinstance(raw, BaseModel) else dict(raw)
        try:
            return self.args_model.model_validate(data)  # type: ignore[return-value]
        except ValidationError as exc:
            raise ToolArgsInvalid(f"{self.name}: {exc}") from exc

    @staticmethod
    def check_document(ctx: RunContext, document_id: str) -> None:
        """Scope lock: the document must sit in one of this (unit's) scopes. `ctx.docs` checks
        the run's scopes; a unit's narrowed `ctx.scope_ids` is checked here (§3.6 plan_core)."""
        record = ctx.docs.document(document_id)
        if record.scope_id not in ctx.scope_ids:
            raise ScopeViolation(
                f"document {document_id!r} is in scope {record.scope_id!r}, outside this unit"
            )

    def spec(self) -> dict[str, Any]:
        """The agent-facing function spec (name, description, JSON schema of the Args)."""
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.args_model.model_json_schema(),
        }


def _count(result: BaseModel) -> int:
    """Items in a result: the length of its first list field, else 1."""
    for value in result.__dict__.values():
        if isinstance(value, list | tuple):
            return len(value)  # pyright: ignore[reportUnknownArgumentType]
    return 1


class ToolSet:
    """The agent-visible tools of one specialist run; both runners consume the same ToolSet."""

    def __init__(self, tools: Mapping[str, Tool[Any, Any]] | None = None) -> None:
        self._tools: dict[str, Tool[Any, Any]] = {}
        for name, tool in (tools or {}).items():
            if name != tool.name:
                raise ValueError(f"tool registered as {name!r} is named {tool.name!r}")
            if not tool.read_only:
                raise TypeError(f"{name}: a ToolSet holds read-only tools only")
            self._tools[name] = tool

    @classmethod
    def empty(cls) -> ToolSet:
        return cls()

    @classmethod
    def of(cls, *tools: Tool[Any, Any]) -> ToolSet:
        return cls({t.name: t for t in tools})

    def __contains__(self, name: object) -> bool:
        return name in self._tools

    def __iter__(self) -> Iterator[str]:
        return iter(self._tools)

    def __len__(self) -> int:
        return len(self._tools)

    def __getitem__(self, name: str) -> Tool[Any, Any]:
        return self._tools[name]

    def is_empty(self) -> bool:
        return not self._tools

    def merged(self, other: ToolSet) -> ToolSet:
        both = dict(self._tools)
        for name in other:
            if name in both:
                raise ValueError(f"tool {name!r} is defined twice")
            both[name] = other[name]
        return ToolSet(both)

    def specs(self) -> list[dict[str, Any]]:
        return [t.spec() for t in self._tools.values()]

    async def call(
        self, name: str, raw_args: Mapping[str, Any] | BaseModel, ctx: RunContext
    ) -> BaseModel:
        """Validate, charge one tool call, run, trace. Raises `BudgetExhausted` before running
        when the budget is already spent, and `KeyError` for a tool not in this set."""
        tool = self._tools[name]
        args = tool.parse_args(raw_args)
        if ctx.budget.exhausted:
            raise BudgetExhausted(f"no budget left for tool {name!r}")
        ctx.budget.charge(tools=1)
        args_json = args.model_dump(mode="json")
        call_id = "TC-" + digest26([ctx.run_id, name, args_json, time.monotonic_ns()])
        ctx.events.emit("tool.started", {"call_id": call_id, "tool": name})
        started = ctx.clock.now()
        error: str | None = None
        result: BaseModel | None = None
        try:
            out: BaseModel = await tool.run(args, ctx)
            result = out
            return out
        except BudgetExhausted:
            raise
        except Exception as exc:
            error = type(exc).__name__
            raise
        finally:
            duration = int((ctx.clock.now() - started).total_seconds() * 1000)
            ref: str | None = None
            summary: str | None = None
            if result is not None:
                body = canonical_json(result.model_dump(mode="json")).encode()
                if tool.transient_result:
                    digest = hashlib.sha256(body).hexdigest()
                    count = _count(result)
                    marker = canonical_json({"sha256": digest, "count": count}).encode()
                    ref = ctx.blobs.put(marker, data_class=DataClass.INTERNAL).ref
                    summary = f"transient: {count} item(s), sha256 {digest[:12]}"
                else:
                    ref = ctx.blobs.put(body, data_class=tool.result_data_class).ref
            ctx.events.emit(
                "tool.call",
                {
                    "call_id": call_id,
                    "tool": name,
                    "args": args_json,
                    "result_ref": ref,
                    "duration_ms": max(0, duration),
                    "error": error,
                    "result_summary": summary,
                },
            )
