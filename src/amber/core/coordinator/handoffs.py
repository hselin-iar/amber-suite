"""handoff_request -> same-run node | follow-up child run | open item (DOC3-overall §3.8; R10).

Routing, in order:
1. A handoff emitted by a leaf (`LEAF_SPECIALISTS`) is dropped and logged.
2. A target specialist or tool that is not registered becomes an open item.
3. A `follow_up` requested from inside a follow-up run (depth 1) becomes an open item
   (`EVIDENCE_INSUFFICIENT`): depth 2 is refused (R10).
4. The coordinator completes the fields it owns (`complete_task`), then the task is validated
   against the RECEIVER's task model (the receiver owns the seam, L-12); a task that does not
   validate becomes an open item.
5. `same_run` -> a plan node (edge kind `handoff`); `follow_up` -> a child run.

Coordinator-completed fields:
- `criteria_set_hash` (BL-HO-4 and every `prequal.assess_vendors` handoff) from the package's
  frozen criteria set, through the wiring's `CompletionSources`;
- `upstream_results[]` on a receiver task that declares it (`LevelBidsTask`,
  CR-DOC3-bid_leveling-02)
  from this request's handoff ledger: one `{reason_code, result_id, caller_finding_ids}` per
  completed handoff the receiving specialist itself requested. Caller-sent entries are kept.
Plan-fill of `constraints` (`PLAN_FILLED`, CR-DOC3-spec_submittal_compliance-01) is not built
(DOC4 §4.5 default): the sender supplies `constraints`.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, cast

from pydantic import BaseModel, ValidationError

from amber.core.contract.base import SpecialistId
from amber.core.contract.envelope import HandoffRequest, OpenItem
from amber.core.contract.ids import digest26
from amber.core.contract.registries import OpenItemReason
from amber.core.coordinator.plans import Node, node_id_for
from amber.core.specialist import BaseSpecialist

__all__ = [
    "LEAF_SPECIALISTS",
    "AsOpenItem",
    "CompletionSources",
    "Decision",
    "Dropped",
    "FollowUp",
    "HandoffLedger",
    "LedgerEntry",
    "NoCompletionSources",
    "SameRun",
    "Source",
    "complete_task",
    "handoff_id",
    "route",
]

log = logging.getLogger(__name__)

LEAF_SPECIALISTS = frozenset({"reviewer_challenger"})
"""Specialists whose handoff requests are dropped and logged (DOC3-reviewer_challenger §P.12)."""

UPSTREAM_FIELD = "upstream_results"
CRITERIA_HASH_FIELD = "criteria_set_hash"


# --- inputs and decisions -------------------------------------------------------------------------


@dataclass(frozen=True)
class Source:
    """The node whose envelope carried the handoff request."""

    run_id: str
    node_id: str
    specialist: SpecialistId
    depth: int
    result_id: str


@dataclass(frozen=True)
class SameRun:
    handoff_id: str
    node: Node


@dataclass(frozen=True)
class FollowUp:
    handoff_id: str
    target: SpecialistId
    tool: str
    task: dict[str, Any]


@dataclass(frozen=True)
class AsOpenItem:
    handoff_id: str
    open_item: OpenItem


@dataclass(frozen=True)
class Dropped:
    handoff_id: str
    reason: str


Decision = SameRun | FollowUp | AsOpenItem | Dropped


def handoff_id(source: Source, handoff: HandoffRequest) -> str:
    """H-<26>: stable per (source node, target, tool, reason, sent task)."""
    return "H-" + digest26(
        [
            source.node_id,
            handoff.target_specialist,
            handoff.tool,
            handoff.reason_code,
            handoff.task,
            handoff.mode,
        ]
    )


# --- the handoff ledger ---------------------------------------------------------------------------


@dataclass
class LedgerEntry:
    handoff_id: str
    source_specialist: SpecialistId
    source_node: str
    reason_code: str
    target: SpecialistId
    tool: str
    mode: Literal["same_run", "follow_up"]
    caller_finding_ids: list[str]
    state: Literal["pending", "scheduled", "denied", "done", "open_item", "dropped"] = "pending"
    result_id: str | None = None


@dataclass
class HandoffLedger:
    """Every handoff of one request, kept across re-calls with the same request_id."""

    entries: dict[str, LedgerEntry] = field(default_factory=lambda: {})

    def record(self, entry: LedgerEntry) -> LedgerEntry:
        return self.entries.setdefault(entry.handoff_id, entry)

    def get(self, hid: str) -> LedgerEntry | None:
        return self.entries.get(hid)

    def done_for(self, source_specialist: str) -> list[LedgerEntry]:
        return [
            e
            for e in self.entries.values()
            if e.source_specialist == source_specialist
            and e.state == "done"
            and e.result_id is not None
        ]


# --- completion -----------------------------------------------------------------------------------


class CompletionSources(Protocol):
    """Values the coordinator reads to complete a task (store-backed in production)."""

    def criteria_set_hash(self, criteria_set_id: str) -> str | None: ...


class NoCompletionSources:
    def criteria_set_hash(self, criteria_set_id: str) -> str | None:
        return None


def complete_task(
    task: Mapping[str, Any],
    model: type[BaseModel],
    *,
    target: str,
    ledger: HandoffLedger,
    sources: CompletionSources,
) -> dict[str, Any]:
    """The task with the coordinator-owned fields filled where the receiver's model has them."""
    out = dict(task)
    fields = model.model_fields
    if CRITERIA_HASH_FIELD in fields and not out.get(CRITERIA_HASH_FIELD):
        cs_id = out.get("criteria_set_id")
        if isinstance(cs_id, str) and cs_id:
            value = sources.criteria_set_hash(cs_id)
            if value is not None:
                out[CRITERIA_HASH_FIELD] = value
    if UPSTREAM_FIELD in fields:
        sent = out.get(UPSTREAM_FIELD)
        existing: list[dict[str, Any]] = (
            [dict(cast(Mapping[str, Any], x)) for x in cast(list[Any], sent)]
            if isinstance(sent, list)
            else []
        )
        known = {x.get("result_id") for x in existing}
        for entry in ledger.done_for(target):
            if entry.result_id in known:
                continue
            existing.append(
                {
                    "reason_code": entry.reason_code,
                    "result_id": entry.result_id,
                    "caller_finding_ids": list(entry.caller_finding_ids),
                }
            )
            known.add(entry.result_id)
        if existing:
            out[UPSTREAM_FIELD] = existing
    return out


# --- routing --------------------------------------------------------------------------------------


def _open_item(source: Source, handoff: HandoffRequest, hid: str, needed: str) -> AsOpenItem:
    item = OpenItem(
        open_item_id="OI-" + digest26([hid, needed]),
        reason_code=OpenItemReason.EVIDENCE_INSUFFICIENT,
        needed=needed,
        from_role=source.specialist,
        question=(
            f"{source.specialist} asked {handoff.target_specialist} ({handoff.tool}, "
            f"{handoff.reason_code}); the coordinator could not schedule it: {needed}"
        ),
        answer_schema={"type": "object"},
        blocking=False,
        deadline=None,
        finding_ids=list(handoff.finding_ids),
        owner_role="operator",
    )
    return AsOpenItem(hid, item)


def route(
    handoff: HandoffRequest,
    *,
    source: Source,
    registry: Mapping[str, type[BaseSpecialist]],
    ledger: HandoffLedger,
    sources: CompletionSources,
) -> Decision:
    hid = handoff_id(source, handoff)
    if source.specialist in LEAF_SPECIALISTS:
        log.warning(
            "dropped handoff %s from leaf %s to %s (%s)",
            hid,
            source.specialist,
            handoff.target_specialist,
            handoff.tool,
        )
        return Dropped(hid, f"{source.specialist} is a leaf; its handoff requests are dropped")
    cls = registry.get(handoff.target_specialist)
    entry = cls.tools.get(handoff.tool) if cls is not None else None
    if cls is None or entry is None:
        return _open_item(
            source, handoff, hid, f"{handoff.target_specialist}.{handoff.tool} is not registered"
        )
    if handoff.mode == "follow_up" and source.depth >= 1:
        return _open_item(
            source,
            handoff,
            hid,
            "a follow-up requested from inside a follow-up run (depth 2 is refused)",
        )
    task = complete_task(
        handoff.task,
        entry.task_model,
        target=handoff.target_specialist,
        ledger=ledger,
        sources=sources,
    )
    if handoff.context is not None and "handoff_context" in entry.task_model.model_fields:
        context = handoff.context.model_copy(
            update={
                "finding_ids": list(
                    dict.fromkeys([*handoff.finding_ids, *handoff.context.finding_ids])
                ),
                "result_ids": list(dict.fromkeys([source.result_id, *handoff.context.result_ids])),
            }
        )
        task["handoff_context"] = context.model_dump(mode="json")
    try:
        entry.task_model.model_validate(task)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = "/".join(str(p) for p in first["loc"]) or "task"
        return _open_item(
            source, handoff, hid, f"the task does not validate against the receiver: {where}"
        )
    if handoff.mode == "follow_up":
        return FollowUp(hid, handoff.target_specialist, handoff.tool, task)
    node = Node(
        node_id_for(handoff.target_specialist, handoff.tool, handoff.task),
        handoff.target_specialist,
        handoff.tool,
        task,
    )
    return SameRun(hid, node)
