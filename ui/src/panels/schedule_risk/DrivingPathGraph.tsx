"use client";

import "@xyflow/react/dist/style.css";
import { Background, Handle, Position, ReactFlow, type Edge, type Node, type NodeProps } from "@xyflow/react";
import type { LogicCyclePayload } from "@/contract";
import type { ScheduleItemSummary } from "./selectors";

export interface DrivingPathGraphProps {
  items: ScheduleItemSummary[];
  cycles: LogicCyclePayload[];
  traceSummaries: Array<{ seq: number; summary: string }>;
  projectFinishRef?: string | null;
}

interface DagNodeData extends Record<string, unknown> {
  label: string;
  sub: string;
  driving: boolean;
  cycle: boolean;
}

function DagNodeCard({ data }: NodeProps<Node<DagNodeData>>) {
  return (
    <div
      className="rg-node"
      data-selected={data.driving || undefined}
      style={data.cycle ? { borderColor: "var(--bad)" } : undefined}
    >
      <Handle type="target" position={Position.Left} isConnectable={false} />
      <div className="rg-title mono">{data.label}</div>
      <div className="rg-tool">{data.sub}</div>
      <Handle type="source" position={Position.Right} isConnectable={false} />
    </div>
  );
}

const nodeTypes = { dag: DagNodeCard };

export function DrivingPathGraph({ items, cycles, traceSummaries, projectFinishRef }: DrivingPathGraphProps) {
  const cycleSet = new Set(cycles.flatMap((c) => c.cycle_activity_refs));
  const nodes: Node<DagNodeData>[] = [];
  const edges: Edge[] = [];
  const seen = new Set<string>();

  items.forEach((item, rowIdx) => {
    const refs = item.finishEffects[0]?.driving_path_activity_refs ?? [];
    const chain = refs.length > 0 ? refs : item.links.map((l) => l.activity_ref);
    chain.forEach((actRef, colIdx) => {
      if (!seen.has(actRef)) {
        seen.add(actRef);
        nodes.push({
          id: actRef,
          type: "dag",
          position: { x: colIdx * 260 + 16, y: rowIdx * 96 + 16 },
          data: {
            label: actRef,
            sub: cycleSet.has(actRef) ? "CYCLE" : `driving (${item.itemId})`,
            driving: refs.includes(actRef),
            cycle: cycleSet.has(actRef),
          },
        });
      }
      if (colIdx > 0) {
        const prev = chain[colIdx - 1]!;
        edges.push({ id: `${prev}->${actRef}`, source: prev, target: actRef });
      }
    });
  });

  if (projectFinishRef && nodes.length > 0 && !seen.has(projectFinishRef)) {
    nodes.push({
      id: projectFinishRef,
      type: "dag",
      position: { x: 820, y: 16 },
      data: { label: projectFinishRef, sub: "Project finish", driving: true, cycle: false },
    });
  }

  return (
    <section className="sr-card" aria-label="Driving path DAG">
      <div className="sr-head">
        <h3>Driving path to finish</h3>
        {cycles.length > 0 && (
          <span className="chip" data-tone="bad">
            {cycles.length} logic cycle(s)
          </span>
        )}
      </div>
      {nodes.length === 0 ? (
        <p className="note">No driving path activity refs recorded yet.</p>
      ) : (
        <div className="sr-dag-frame">
          <ReactFlow
            nodes={nodes}
            edges={edges}
            nodeTypes={nodeTypes}
            fitView
            nodesDraggable={false}
            nodesConnectable={false}
          >
            <Background gap={16} size={1} />
          </ReactFlow>
        </div>
      )}
      {traceSummaries.length > 0 && (
        <ul className="plain">
          {traceSummaries.map((t) => (
            <li key={t.seq} className="note mono">
              trace_path #{t.seq}: {t.summary}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
