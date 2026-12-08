"""fold(events) -> RunState: the run's console state from its event stream (DOC3-overall §3.9).

The same algorithm runs in the UI (TypeScript, A11). Both sides are golden-tested against the
shared JSON fixtures in `fixtures/events/` (`{"events": [...], "state": {...}}`), so the state is
plain JSON: dicts, lists, strings, numbers. `GET /v1/runs/{id}/state?at_seq=N` folds the events up
to `seq <= N` with this function (CR-overall-25).

Rules (keep them in step with the TS reducer):
- events are applied in `seq` order; an event with `seq <= last_seq` is ignored (resume overlap);
- a node's coordinator step (`step_name` starting `node:`) moves the node to `running` and, on
  `step.finished`, to the payload's `status`; any other step only counts against its node;
- `run.paused` / `run.resumed` flip `paused`; `run.finished` sets the terminal `status`.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from amber.core.contract.events import RunEvent

__all__ = ["NODE_STEP_PREFIX", "fold", "initial_state"]

NODE_STEP_PREFIX = "node:"
"""`step_name` of the coordinator's own step around one plan node."""


def initial_state(run_id: str) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "status": "pending",
        "paused": False,
        "last_seq": 0,
        "size": None,
        "mode": None,
        "profile": None,
        "budgets": None,
        "budget_remaining": None,
        "nodes": {},
        "edges": [],
        "handoffs": {},
        "open_items": {},
        "findings": [],
        "stale": [],
        "controls": {},
        "counts": {"steps": 0, "llm_calls": 0, "tool_calls": 0, "tokens_in": 0, "tokens_out": 0},
    }


def _node(state: dict[str, Any], node_id: str | None) -> dict[str, Any] | None:
    if node_id is None:
        return None
    nodes: dict[str, Any] = state["nodes"]
    if node_id not in nodes:
        nodes[node_id] = {
            "specialist": None,
            "tool": None,
            "depends_on": [],
            "budget_max": {},
            "status": "planned",
            "steps_started": 0,
            "steps_finished": 0,
            "budget_remaining": None,
        }
    return nodes[node_id]


def _apply(state: dict[str, Any], e: RunEvent) -> None:
    kind, p = e.kind, e.payload
    if kind == "run.planned":
        state["size"] = p["size"]
        state["budgets"] = p["budgets"]
        for n in p["nodes"]:
            node = _node(state, n["node_id"]) or {}
            node.update(
                specialist=n["specialist"],
                tool=n["tool"],
                depends_on=list(n["depends_on"]),
                budget_max=n["budget_max"],
            )
        known = {edge["edge_id"] for edge in state["edges"]}
        for edge in p["edges"]:
            if edge["edge_id"] not in known:
                state["edges"].append(
                    {
                        "edge_id": edge["edge_id"],
                        "from": edge["from"],
                        "to": edge["to"],
                        "kind": edge["kind"],
                    }
                )
    elif kind == "run.started":
        state["status"] = "running"
        state["mode"] = p["mode"]
        state["profile"] = {"id": p["deployment_profile_id"], "hash": p["profile_hash"]}
    elif kind == "run.paused":
        state["paused"] = True
    elif kind == "run.resumed":
        state["paused"] = False
    elif kind == "run.finished":
        state["status"] = p["status"]
        state["paused"] = False
    elif kind in ("step.started", "step.finished"):
        node = _node(state, e.node_id)
        own = str(p["step_name"]).startswith(NODE_STEP_PREFIX)
        if kind == "step.started":
            if node is not None:
                if own:
                    node["status"] = "running"
                else:
                    node["steps_started"] += 1
        else:
            state["budget_remaining"] = p["budget_remaining"]
            if node is not None:
                if own:
                    node["status"] = p.get("status", "complete")
                else:
                    node["steps_finished"] += 1
                    state["counts"]["steps"] += 1
                node["budget_remaining"] = p["budget_remaining"]
    elif kind == "budget.changed":
        state["budget_remaining"] = p["budget_remaining"]
    elif kind == "llm.call":
        counts = state["counts"]
        counts["llm_calls"] += 1
        counts["tokens_in"] += int(p["tokens_in"])
        counts["tokens_out"] += int(p["tokens_out"])
    elif kind == "tool.call":
        state["counts"]["tool_calls"] += 1
    elif kind.startswith("handoff."):
        key = e.edge_id or f"{p['target_specialist']}:{p['tool']}"
        entry = state["handoffs"].setdefault(
            key,
            {
                "target_specialist": p["target_specialist"],
                "tool": p["tool"],
                "reason_code": p["reason_code"],
                "mode": p["mode"],
                "from_node": e.node_id,
                "state": "requested",
            },
        )
        entry["state"] = kind.removeprefix("handoff.")
        for extra_key in ("handoff_id", "decision_source", "deadline_at"):
            if extra_key in p:
                entry[extra_key] = p[extra_key]
    elif kind == "open_item.created":
        state["open_items"][p["open_item_id"]] = {
            "reason_code": p["reason_code"],
            "blocking": p["blocking"],
            "owner_role": p["owner_role"],
            "finding_ids": list(p["finding_ids"]),
            "state": "open",
        }
    elif kind in ("open_item.answered", "open_item.expired"):
        item = state["open_items"].get(p["open_item_id"])
        if item is not None:
            item["state"] = "answered" if kind == "open_item.answered" else "expired"
    elif kind == "finding.emitted":
        if p["finding_id"] not in state["findings"]:
            state["findings"].append(p["finding_id"])
    elif kind == "finding.stale":
        if p["freshness_to"] != "fresh" and p["finding_id"] not in state["stale"]:
            state["stale"].append(p["finding_id"])
        elif p["freshness_to"] == "fresh" and p["finding_id"] in state["stale"]:
            state["stale"].remove(p["finding_id"])
    elif kind.startswith("control."):
        entry = state["controls"].setdefault(
            p["command_id"], {"command": p["command"], "state": "requested", "reason": None}
        )
        entry["state"] = kind.removeprefix("control.")
        if kind == "control.rejected":
            entry["reason"] = p["reason"]


def fold(
    events: Iterable[RunEvent], *, run_id: str | None = None, at_seq: int | None = None
) -> dict[str, Any]:
    """Fold a run's events (any order; duplicates ignored) into its state, up to `at_seq`."""
    ordered = sorted(events, key=lambda e: e.seq)
    rid = run_id or (ordered[0].run_id if ordered else "")
    state = initial_state(rid)
    for event in ordered:
        if event.run_id != rid or event.seq <= state["last_seq"]:
            continue
        if at_seq is not None and event.seq > at_seq:
            break
        _apply(state, event)
        state["last_seq"] = event.seq
    return state
