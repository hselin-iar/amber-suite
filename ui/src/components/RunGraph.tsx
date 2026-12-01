"use client";
/**
 * The call plan as a live DAG (@xyflow/react, laid out by elkjs): one node per plan node, coloured
 * and labelled by its recorded status, with what is left of its tool budget; edges from the plan
 * and from handoffs. Everything comes from the folded RunState; nothing is inferred.
 */
import "@xyflow/react/dist/style.css";
import {
  Background,
  Handle,
  Position,
  ReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import ELK from "elkjs/lib/elk.bundled.js";
import { useEffect, useMemo, useState } from "react";
import type { RunState } from "@/lib/reducer";
import { BudgetBar } from "./BudgetBar";
import { StatusChip } from "./StatusChip";

export interface RunGraphProps {
  state: RunState;
  selected?: string | null;
  onSelect?: (nodeId: string) => void;
}

interface PlanNodeData extends Record<string, unknown> {
  nodeId: string;
  title: string;
  tool: string;
  status: string;
  steps: string;
  toolsLeft: number | null;
  toolsMax: number | null;
  ghost: boolean;
  selected: boolean;
}

const W = 236;
const H = 112;

function num(v: unknown): number | null {
  return typeof v === "number" ? v : null;
}

function PlanNodeCard({ data }: NodeProps<Node<PlanNodeData>>) {
  return (
    <div
      className="rg-node"
      data-ghost={data.ghost || undefined}
      data-selected={data.selected || undefined}
      data-testid={`graph-node-${data.nodeId}`}
    >
      <Handle type="target" position={Position.Left} isConnectable={false} />
      <div className="rg-head">
        <span className="rg-title">{data.title}</span>
        <StatusChip status={data.status} />
      </div>
      <div className="rg-tool mono">{data.tool}</div>
      {data.ghost ? (
        <div className="rg-steps">handoff, not in the plan</div>
      ) : (
        <>
          <div className="rg-steps">{data.steps}</div>
          <BudgetBar label="tools" remaining={data.toolsLeft} max={data.toolsMax} />
        </>
      )}
      <Handle type="source" position={Position.Right} isConnectable={false} />
    </div>
  );
}

const nodeTypes = { plan: PlanNodeCard };

/** Graph model from the run state (pure; exported for tests). */
export function graphModel(state: RunState, selected?: string | null) {
  const nodes: Node<PlanNodeData>[] = [];
  const edges: Edge[] = [];
  const bySpecialist = new Map<string, string>();
  for (const [id, n] of Object.entries(state.nodes)) {
    if (n.specialist) bySpecialist.set(n.specialist, id);
    nodes.push({
      id,
      type: "plan",
      position: { x: 0, y: 0 },
      data: {
        nodeId: id,
        title: n.specialist ?? "node",
        tool: n.tool ?? "",
        status: n.status,
        steps: `${n.steps_finished} of ${n.steps_started} steps finished`,
        toolsLeft: num(n.budget_remaining?.tools),
        toolsMax: num(n.budget_max.tools),
        ghost: false,
        selected: selected === id,
      },
    });
    for (const dep of n.depends_on) {
      edges.push({ id: `dep:${dep}->${id}`, source: dep, target: id, type: "smoothstep" });
    }
  }
  for (const e of state.edges) {
    if (!edges.some((x) => x.source === e.from && x.target === e.to)) {
      edges.push({
        id: e.edge_id,
        source: e.from,
        target: e.to,
        type: "smoothstep",
        animated: e.kind === "follow_up",
        label: e.kind === "data" ? undefined : e.kind.replace("_", " "),
      });
    }
  }
  for (const [key, h] of Object.entries(state.handoffs)) {
    const target = bySpecialist.get(h.target_specialist);
    const targetId = target ?? `handoff:${key}`;
    if (target === undefined) {
      nodes.push({
        id: targetId,
        type: "plan",
        position: { x: 0, y: 0 },
        data: {
          nodeId: targetId,
          title: h.target_specialist,
          tool: h.tool,
          status: h.state,
          steps: "",
          toolsLeft: null,
          toolsMax: null,
          ghost: true,
          selected: false,
        },
      });
    }
    if (h.from_node && !edges.some((x) => x.source === h.from_node && x.target === targetId)) {
      edges.push({
        id: `handoff:${key}`,
        source: h.from_node,
        target: targetId,
        type: "smoothstep",
        label: `${h.reason_code} · ${h.state}`,
        animated: h.state === "requested",
      });
    }
  }
  return { nodes, edges };
}

const elk = new ELK();

async function layout(nodes: Node<PlanNodeData>[], edges: Edge[]) {
  const ids = new Set(nodes.map((n) => n.id));
  const graph = await elk.layout({
    id: "root",
    layoutOptions: {
      "elk.algorithm": "layered",
      "elk.direction": "RIGHT",
      "elk.spacing.nodeNode": "40",
      "elk.layered.spacing.nodeNodeBetweenLayers": "140",
    },
    children: nodes.map((n) => ({ id: n.id, width: W, height: H })),
    edges: edges
      .filter((e) => ids.has(e.source) && ids.has(e.target))
      .map((e) => ({ id: e.id, sources: [e.source], targets: [e.target] })),
  });
  const pos = new Map((graph.children ?? []).map((c) => [c.id, { x: c.x ?? 0, y: c.y ?? 0 }]));
  return nodes.map((n) => ({ ...n, position: pos.get(n.id) ?? n.position }));
}

export function RunGraph({ state, selected, onSelect }: RunGraphProps) {
  const model = useMemo(() => graphModel(state, selected), [state, selected]);
  const shape = model.nodes.map((n) => n.id).join("|") + "#" + model.edges.map((e) => e.id).join("|");
  const [placed, setPlaced] = useState<{ shape: string; pos: Map<string, { x: number; y: number }> } | null>(null);

  useEffect(() => {
    let live = true;
    layout(model.nodes, model.edges)
      .then((nodes) => {
        if (live) setPlaced({ shape, pos: new Map(nodes.map((n) => [n.id, n.position])) });
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
    // Re-layout only when the graph's shape changes; status updates reuse the positions.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shape]);

  // Until ELK answers for this shape, a simple row layout keeps every node visible.
  const positions = placed?.shape === shape ? placed.pos : null;
  const nodes = model.nodes.map((n, i) => ({
    ...n,
    position: positions?.get(n.id) ?? { x: i * (W + 64), y: 0 },
  }));

  if (model.nodes.length === 0) {
    return (
      <div className="rg-frame rg-empty" role="status">
        No plan recorded yet. The graph draws itself when the coordinator emits <code>run.planned</code>.
      </div>
    );
  }
  return (
    <div
      className="rg-frame"
      role="figure"
      aria-label="Run graph"
      style={{ ["--rg-height" as string]: `${model.nodes.length <= 2 ? 240 : 360}px` }}
    >
      <ReactFlow
        nodes={nodes}
        edges={model.edges}
        nodeTypes={nodeTypes}
        fitView
        fitViewOptions={{ padding: 0.2, maxZoom: 1 }}
        nodesDraggable={false}
        nodesConnectable={false}
        elementsSelectable
        onNodeClick={(_, n) => onSelect?.(n.id)}
        minZoom={0.3}
      >
        <Background gap={24} size={1} color="#c5d6da" />
      </ReactFlow>
    </div>
  );
}
