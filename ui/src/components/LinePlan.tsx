"use client";
/**
 * The call plan as a line diagram: one painted line per plan node, starting one column after the
 * lanes it depends on; each recorded step is a named station along it, the step in progress is
 * lit, a finished node ends in an interchange ring, and dependencies and handoffs run as
 * connectors that turn only at 45 degrees. A node with nothing recorded yet is chalk: planned,
 * not done. The diagram sizes itself to its frame; on a narrow frame the lines stack in one column
 * and connectors drop between them. Everything is read from `locatePlan` (recorded events + state).
 */
import { useEffect, useMemo, useState } from "react";
import { laneDepths, type Lane, type LocatePlan } from "@/lib/plan-lines";
import { StatusIcon, statusTone, statusWord } from "./StatusChip";

const PAD_X = 28;
const PAD_TOP = 70;
const ROW = 132;
const GAP = 96; // between one column's line end and the next column's start
const STACK_BELOW = 620; // frame width under which the lines stack in one column
const LABEL_MIN = 40; // station spacing that leaves room for every step name (labels alternate above/below)

export interface LinePlanProps {
  plan: LocatePlan;
  selected?: string | null;
  onSelect?: (nodeId: string) => void;
}

interface Placed {
  lane: Lane;
  x0: number;
  x1: number;
  y: number;
}

/** The frame's content width; a callback ref, so a frame that mounts later is still measured. */
function useFrameWidth(): [(el: HTMLDivElement | null) => void, number] {
  const [el, setEl] = useState<HTMLDivElement | null>(null);
  const [width, setWidth] = useState(1100);
  useEffect(() => {
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(([entry]) => {
      if (entry) setWidth(Math.round(entry.contentRect.width));
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [el]);
  return [setEl, width];
}

function place(plan: LocatePlan, width: number): Placed[] {
  const depth = laneDepths(plan.lanes);
  const cols = Math.max(1, ...[...depth.values()].map((d) => d + 1));
  const stacked = cols > 1 && width < STACK_BELOW;
  const inner = Math.max(260, width - 2 * PAD_X);
  const col = stacked ? inner : (inner + GAP) / cols;
  const len = stacked || cols === 1 ? Math.min(inner, 760) : col - GAP;
  return plan.lanes.map((lane, row) => {
    const x0 = PAD_X + (stacked ? 0 : (depth.get(lane.nodeId) ?? 0) * col);
    return { lane, x0, x1: x0 + len, y: PAD_TOP + row * ROW };
  });
}

/** Out of the parent's terminus and into the child's start, turning only at 45 degrees. */
function connector(from: Placed, to: Placed): string {
  const dy = to.y - from.y;
  if (to.x0 > from.x1) {
    if (dy === 0) return `M ${from.x1} ${from.y} H ${to.x0}`;
    const xm = Math.max(from.x1 + 24, to.x0 - 30);
    const c = Math.min(12, Math.abs(dy) / 2) * Math.sign(dy);
    const cx = Math.abs(c);
    return `M ${from.x1} ${from.y} H ${xm - cx} L ${xm} ${from.y + c} V ${to.y - c} L ${xm + cx} ${to.y} H ${to.x0}`;
  }
  // stacked: drop from the terminus, run back along the gap, drop into the start
  const ym = from.y + Math.min(62, dy / 2);
  const c = 10;
  return `M ${from.x1} ${from.y} V ${ym - c} L ${from.x1 - c} ${ym} H ${to.x0 + c} L ${to.x0} ${ym + c} V ${to.y}`;
}

/** SVG text does not ellipsize: cut to the width it is given (approximate glyph width). */
function fit(label: string, width: number, glyph: number): string {
  const max = Math.floor(width / glyph);
  return label.length > max ? `${label.slice(0, Math.max(1, max - 1))}…` : label;
}

function SvgChip({ status, x, y }: { status: string; x: number; y: number }) {
  const word = statusWord(status);
  const w = 26 + word.length * 7.1;
  return (
    <g className="lp-chip" data-tone={statusTone(status)} transform={`translate(${x - w} ${y})`}>
      <rect width={w} height={20} rx={10} />
      <StatusIcon status={status} x={7} y={3.5} width={13} height={13} strokeWidth={2.25} aria-hidden="true" />
      <text x={23} y={14}>{word}</text>
    </g>
  );
}

function LaneLine({ p, byId, selected, onSelect }: {
  p: Placed;
  byId: Map<string, Placed>;
  selected: boolean;
  onSelect?: (id: string) => void;
}) {
  const { lane, x0, x1, y } = p;
  const len = x1 - x0;
  const started = lane.start !== null;
  const done = lane.end !== null;
  const n = lane.steps.length;
  const gapPx = len / (n + 1);
  const stationX = (i: number) => x0 + (i + 1) * gapPx;
  const live = lane.steps.findIndex((s) => s.end === null);
  const finished = lane.steps.filter((s) => s.end !== null).length;
  // paint reaches the last finished station, or the whole line once the node closed
  const paintTo = done ? x1 : started ? (finished > 0 ? stationX(finished - 1) : x0 + 10) : x0;
  // every step is named when there is room; otherwise the live (or last) one is
  const named = gapPx >= LABEL_MIN ? lane.steps.map((_, i) => i) : n > 0 ? [live >= 0 ? live : n - 1] : [];
  const word = statusWord(lane.status);
  // clear of a connector that drops into the start of the line
  const nameX = x0 + (lane.from.length > 0 ? 16 : 0);
  const name = fit(lane.specialist, len - 140, 7.6);
  const fromRoom = len - 150 - name.length * 7.6;
  const from = lane.from.length > 0 ? `from ${lane.from.map((f) => byId.get(f)?.lane.specialist ?? f).join(", ")}` : "";
  return (
    <g
      className="lp-lane"
      data-paint={lane.paint}
      data-selected={selected || undefined}
      data-ghost={lane.ghost || undefined}
      data-testid={`graph-node-${lane.nodeId}`}
      role="button"
      tabIndex={0}
      aria-pressed={selected}
      aria-label={`${lane.specialist}, ${word}, ${finished} of ${n} steps finished${lane.ghost ? ", handoff not in the plan" : ""}`}
      onClick={() => onSelect?.(lane.nodeId)}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onSelect?.(lane.nodeId);
        }
      }}
    >
      {lane.from.map((f) => {
        const src = byId.get(f);
        return src ? <path key={f} className="lp-link" data-ghost={lane.ghost || undefined} d={connector(src, p)} /> : null;
      })}
      <rect className="lp-hit" x={x0 - 12} y={y - 60} width={len + 28} height={ROW - 4} />
      {selected && <line className="lp-halo" x1={x0} y1={y} x2={x1} y2={y} />}
      <line className="lp-chalk-casing" x1={x0} y1={y} x2={x1} y2={y} />
      <line className="lp-chalk" x1={x0} y1={y} x2={x1} y2={y} />
      {paintTo > x0 && <line className="lp-paint" x1={x0} y1={y} x2={paintTo} y2={y} />}
      {lane.from.length > 0 && <circle className="lp-interchange" cx={x0} cy={y} r={7} />}
      {lane.steps.map((s, i) => (
        <g key={s.seq} className="lp-station" data-state={i === live ? "live" : s.end === null ? "open" : "done"}>
          {i === live && <circle className="lp-pulse" cx={stationX(i)} cy={y} r={9} />}
          <circle cx={stationX(i)} cy={y} r={i === live ? 6 : 5} />
          <title>{`${s.name} · ${s.end === null ? "running" : s.status}`}</title>
        </g>
      ))}
      {named.map((i) => {
        const s = lane.steps[i]!;
        const above = i % 2 === 0;
        const room = named.length > 1 ? 2 * gapPx - 10 : Math.max(gapPx * 2, 120);
        return (
          <g key={`label-${s.seq}`}>
            <line className="lp-tick" x1={stationX(i)} y1={above ? y - 8 : y + 8} x2={stationX(i)} y2={above ? y - 14 : y + 14} />
            <text className="lp-step" data-live={i === live || undefined} x={stationX(i)} y={above ? y - 18 : y + 27} textAnchor="middle">
              {fit(i === live ? `${s.name} · now` : s.name, room, 6.6)}
            </text>
          </g>
        );
      })}
      {done && <circle className="lp-terminus" cx={x1} cy={y} r={8} />}
      <text className="lp-name" x={nameX} y={y - 40}>{name}</text>
      {from && fromRoom >= 120 && (
        <text className="lp-from" x={nameX + name.length * 7.6 + 10} y={y - 40}>
          {fit(from, fromRoom, 6.4)}
        </text>
      )}
      <text className="lp-tool" x={x0} y={y + 48}>{fit(lane.tool || (lane.ghost ? "handoff, not in the plan" : ""), len, 7.2)}</text>
      <SvgChip status={lane.status} x={x1 + 8} y={y - 55} />
    </g>
  );
}

export function LinePlan({ plan, selected, onSelect }: LinePlanProps) {
  const [frame, width] = useFrameWidth();
  const placed = useMemo(() => place(plan, width), [plan, width]);
  if (plan.lanes.length === 0) {
    return (
      <div className="lp-frame lp-empty" role="status">
        No plan recorded yet. The lines draw themselves when the coordinator emits <code>run.planned</code>.
      </div>
    );
  }
  const byId = new Map(placed.map((p) => [p.lane.nodeId, p]));
  const svgWidth = Math.max(width, Math.max(...placed.map((p) => p.x1)) + PAD_X + 8);
  const height = PAD_TOP + (placed.length - 1) * ROW + 64;
  return (
    <div ref={frame} className="lp-frame" role="figure" aria-label="Call plan">
      <svg className="lp-svg" width={svgWidth} height={height} viewBox={`0 0 ${svgWidth} ${height}`}>
        {placed.map((p) => (
          <LaneLine key={p.lane.nodeId} p={p} byId={byId} selected={selected === p.lane.nodeId} onSelect={onSelect} />
        ))}
      </svg>
    </div>
  );
}
