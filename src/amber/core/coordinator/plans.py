"""Call plans: nodes, edges, templates and the cycle check (DOC3-overall §3.8; DOC2-overall §2.4).

A plan is a DAG of nodes (one specialist tool call each) joined by edges of kind `data` (template
order), `handoff` (a same-run handoff) or `follow_up` (a child run). Two graphs must stay acyclic:
- the node graph (`depends_on`), and
- the call graph between specialists: within one run a specialist that feeds another is never fed
  by it ("lead_time feeds schedule_risk; schedule_risk never feeds back"). Follow-up edges are not
  part of the run's call graph (that is why a cycle-prone seam is a follow-up run).

A plan that breaks either rule raises `CycleRejected` (error code `CYCLE_REJECTED`).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from amber.core.contract.base import SpecialistId, TaskSize
from amber.core.contract.envelope import Request
from amber.core.contract.events import PlanEdge, PlanNode
from amber.core.contract.ids import canonical_json, digest26
from amber.core.contract.registries import ErrorCode
from amber.core.errors import register

__all__ = [
    "ASSESS_PACKAGE",
    "PLAN_TEMPLATES",
    "CycleRejected",
    "EdgeKind",
    "Node",
    "Plan",
    "PlanTemplate",
    "TemplateNode",
    "node_id_for",
]

EdgeKind = Literal["data", "handoff", "follow_up"]


class CycleRejected(ValueError):
    """The plan's node graph or its specialist call graph has a cycle."""


register(CycleRejected, ErrorCode.CYCLE_REJECTED, False)


def node_id_for(specialist: str, tool: str, task: Mapping[str, Any]) -> str:
    """N-<26>: one node per (specialist, tool, task); a repeated handoff reuses the node."""
    return "N-" + digest26([specialist, tool, canonical_json(dict(task))])


@dataclass(frozen=True)
class Node:
    node_id: str
    specialist: SpecialistId
    tool: str
    task: Mapping[str, Any]
    depends_on: tuple[str, ...] = ()

    def event(self, budget_max: Mapping[str, Any]) -> PlanNode:
        return PlanNode(
            node_id=self.node_id,
            specialist=self.specialist,
            tool=self.tool,
            budget_max=dict(budget_max),
            depends_on=list(self.depends_on),
        )


@dataclass(frozen=True)
class Edge:
    edge_id: str
    from_node: str
    to_node: str
    kind: EdgeKind

    def event(self) -> PlanEdge:
        return PlanEdge.model_validate(
            {"edge_id": self.edge_id, "from": self.from_node, "to": self.to_node, "kind": self.kind}
        )


@dataclass
class Plan:
    nodes: dict[str, Node] = field(default_factory=lambda: {})
    edges: list[Edge] = field(default_factory=lambda: [])

    # --- building ------------------------------------------------------------------------------

    def add(self, node: Node, *, parent: str | None = None, kind: EdgeKind = "data") -> Edge | None:
        """Add a node (or reuse an equal one) and the edge from `parent`; the result is checked
        and rolled back on a cycle."""
        existing = self.nodes.get(node.node_id)
        added = existing is None
        if added:
            self.nodes[node.node_id] = node
        edge: Edge | None = None
        if parent is not None:
            edge = Edge("E-" + digest26([parent, node.node_id, kind]), parent, node.node_id, kind)
            if any(e.edge_id == edge.edge_id for e in self.edges):
                edge = None
            else:
                self.edges.append(edge)
                if kind != "follow_up" and parent not in self.nodes[node.node_id].depends_on:
                    current = self.nodes[node.node_id]
                    self.nodes[node.node_id] = Node(
                        current.node_id,
                        current.specialist,
                        current.tool,
                        current.task,
                        (*current.depends_on, parent),
                    )
        try:
            self.check()
        except CycleRejected:
            if edge is not None:
                self.edges.remove(edge)
            if added:
                del self.nodes[node.node_id]
            else:
                self.nodes[node.node_id] = existing
            raise
        return edge

    # --- checks --------------------------------------------------------------------------------

    def check(self) -> None:
        for node in self.nodes.values():
            for dep in node.depends_on:
                if dep not in self.nodes:
                    raise CycleRejected(f"{node.node_id} depends on unknown node {dep}")
        _acyclic(
            {n.node_id: set(n.depends_on) for n in self.nodes.values()},
            what="node graph",
        )
        calls: dict[str, set[str]] = {n.specialist: set() for n in self.nodes.values()}
        for edge in self.edges:
            if edge.kind == "follow_up":
                continue
            src = self.nodes[edge.from_node].specialist
            dst = self.nodes[edge.to_node].specialist
            if src != dst:
                calls.setdefault(dst, set()).add(src)
        _acyclic(calls, what="specialist call graph")

    def order(self) -> list[Node]:
        """Nodes in a dependency-respecting order (insertion order breaks ties)."""
        done: set[str] = set()
        out: list[Node] = []
        pending = list(self.nodes.values())
        while pending:
            ready = [n for n in pending if set(n.depends_on) <= done]
            if not ready:
                raise CycleRejected("no runnable node: the plan has a cycle")
            for n in ready:
                out.append(n)
                done.add(n.node_id)
            pending = [n for n in pending if n.node_id not in done]
        return out


def _acyclic(deps: Mapping[str, Iterable[str]], *, what: str) -> None:
    """Depth-first search; `deps[x]` are the vertices x depends on."""
    WHITE, GREY, BLACK = 0, 1, 2
    colour = dict.fromkeys(deps, WHITE)

    def visit(v: str, path: list[str]) -> None:
        colour[v] = GREY
        for w in deps.get(v, ()):
            c = colour.get(w, WHITE)
            if c == GREY:
                cycle = [*path[path.index(w) :], v, w] if w in path else [v, w]
                raise CycleRejected(f"{what} has a cycle: {' -> '.join(cycle)}")
            if c == WHITE:
                colour.setdefault(w, WHITE)
                visit(w, [*path, v])
        colour[v] = BLACK

    for v in list(deps):
        if colour[v] == WHITE:
            visit(v, [])


# --- templates ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class TemplateNode:
    key: str
    specialist: SpecialistId
    tool: str
    after: tuple[str, ...] = ()
    """Keys of template nodes this one depends on (data edges)."""


@dataclass(frozen=True)
class PlanTemplate:
    """A fixed call-plan template (`suite.assess_package`). Each entry node gets the request's
    task; downstream work arrives as handoff requests while the plan runs (DOC2 §2.4 data flow)."""

    name: str
    size: TaskSize
    nodes: tuple[TemplateNode, ...]

    def build(self, request: Request) -> Plan:
        plan = Plan()
        ids: dict[str, str] = {}
        for t in self.nodes:
            task = dict(request.task)
            node = Node(node_id_for(t.specialist, t.tool, task), t.specialist, t.tool, task)
            if not t.after:
                plan.add(node)
            for parent in t.after:
                plan.add(node, parent=ids[parent], kind="data")
            ids[t.key] = node.node_id
        plan.check()
        return plan


ASSESS_PACKAGE = PlanTemplate(
    name="suite.assess_package",
    size="large",
    nodes=(TemplateNode("level", "bid_leveling", "bid_leveling.level_bids"),),
)
"""Award readiness (DOC1 §1.4): bid leveling is the entry; compliance, lead time, schedule risk
and pre-qualification join through its handoff requests; the reviewer through triggers (A10)."""

PLAN_TEMPLATES: dict[str, PlanTemplate] = {ASSESS_PACKAGE.name: ASSESS_PACKAGE}
