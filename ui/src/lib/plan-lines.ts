/**
 * The run as locate lines: one lane per plan node (plus a ghost lane per handoff not in the plan),
 * each carrying the marks the stream recorded for it, placed on one shared time scale.
 *
 * Pure and display-only: every value is read from a recorded event or the folded RunState
 * (timestamps, `duration_ms`, `latency_ms`, token counts, verifier checks). Nothing is inferred:
 * a node with no recorded start has no segment, and a duration nobody recorded is zero.
 */
import type { RunEvent } from "@/contract";
import { NODE_STEP_PREFIX, type RunState } from "./reducer";

export const PAINTS = ["blue", "green", "purple", "orange", "pink", "yellow"] as const;
export type Paint = (typeof PAINTS)[number];

/** A specialist keeps its paint across runs; a clash inside one run takes the next free paint. */
const PREFERRED: Record<string, Paint> = {
  bid_leveling: "blue",
  spec_submittal_compliance: "green",
  schedule_delivery_risk: "purple",
  lead_time_prediction: "orange",
  product_discovery: "yellow",
  vendor_discovery: "pink",
  vendor_prequalification: "green",
  reviewer_challenger: "purple",
  private_deployment: "blue",
};

export interface StepSeg {
  seq: number;
  name: string;
  start: number;
  /** null while the step is still running */
  end: number | null;
  status: string;
}

export interface TimedMark {
  seq: number;
  t: number;
  dur: number;
  label: string;
}

export interface ModelMark extends TimedMark {
  tokensIn: number;
  tokensOut: number;
}

export interface CheckMark {
  seq: number;
  t: number;
  claim: string;
  checks: [string, string][];
}

export interface PointMark {
  seq: number;
  t: number;
  label: string;
}

export interface Lane {
  nodeId: string;
  specialist: string;
  tool: string;
  paint: Paint;
  status: string;
  /** a handoff target that is not in the plan */
  ghost: boolean;
  /** lanes this one starts from: plan dependencies, edges and handoff sources */
  from: string[];
  start: number | null;
  end: number | null;
  steps: StepSeg[];
  tools: TimedMark[];
  models: ModelMark[];
  checks: CheckMark[];
  findings: PointMark[];
  gates: PointMark[];
}

export interface LocatePlan {
  lanes: Lane[];
  /** ms from the run's first event to its last recorded mark */
  end: number;
  /** epoch ms of the first event (0 when there are no events) */
  origin: number;
}

const ms = (ts: unknown): number => (typeof ts === "string" ? Date.parse(ts) : Number.NaN);
const num = (v: unknown): number => (typeof v === "number" && Number.isFinite(v) ? v : 0);
const text = (v: unknown): string => (typeof v === "string" ? v : "");

function tsOf(e: RunEvent): number {
  return ms((e as unknown as { ts?: string }).ts);
}

/** The paint a specialist keeps across runs (undefined for an id with no preferred paint). */
export function preferredPaint(specialist: string): Paint | undefined {
  return PREFERRED[specialist];
}

function paintFor(specialist: string, taken: Set<Paint>): Paint {
  const want = PREFERRED[specialist];
  if (want && !taken.has(want)) return want;
  return PAINTS.find((p) => !taken.has(p)) ?? want ?? "blue";
}

export function locatePlan(events: readonly RunEvent[], state: RunState): LocatePlan {
  const stamped = events.filter((e) => Number.isFinite(tsOf(e)));
  const origin = stamped.length ? Math.min(...stamped.map(tsOf)) : 0;
  const rel = (e: RunEvent) => {
    const t = tsOf(e);
    return Number.isFinite(t) ? t - origin : 0;
  };

  const lanes = new Map<string, Lane>();
  const taken = new Set<Paint>();
  const bySpecialist = new Map<string, string>();
  const make = (nodeId: string, specialist: string, tool: string, status: string, ghost: boolean, from: string[]) => {
    const paint = paintFor(specialist, taken);
    taken.add(paint);
    const lane: Lane = {
      nodeId, specialist, tool, paint, status, ghost, from,
      start: null, end: null, steps: [], tools: [], models: [], checks: [], findings: [], gates: [],
    };
    lanes.set(nodeId, lane);
    return lane;
  };

  for (const [id, n] of Object.entries(state.nodes)) {
    const specialist = n.specialist ?? "node";
    bySpecialist.set(specialist, id);
    make(id, specialist, n.tool ?? "", n.status, false, [...n.depends_on]);
  }
  for (const e of state.edges) {
    const lane = lanes.get(e.to);
    if (lane && !lane.from.includes(e.from)) lane.from.push(e.from);
  }
  for (const [key, h] of Object.entries(state.handoffs)) {
    const target = bySpecialist.get(h.target_specialist);
    if (target === undefined) {
      make(`handoff:${key}`, h.target_specialist, h.tool, h.state, true, h.from_node ? [h.from_node] : []);
    } else if (h.from_node) {
      const lane = lanes.get(target);
      if (lane && !lane.from.includes(h.from_node)) lane.from.push(h.from_node);
    }
  }

  const open = new Map<string, StepSeg>();
  let end = 0;
  for (const e of events) {
    const lane = e.node_id ? lanes.get(e.node_id) : undefined;
    if (!lane) continue;
    const t = rel(e);
    const p = e.payload as Record<string, unknown>;
    end = Math.max(end, t);
    switch (e.kind) {
      case "step.started": {
        const name = String(p.step_name ?? "");
        if (name.startsWith(NODE_STEP_PREFIX)) {
          lane.start = lane.start === null ? t : Math.min(lane.start, t);
        } else {
          const seg: StepSeg = { seq: e.seq, name, start: t, end: null, status: "running" };
          lane.steps.push(seg);
          open.set(`${lane.nodeId}|${text(p.idempotency_key) || name}`, seg);
        }
        break;
      }
      case "step.finished": {
        const name = String(p.step_name ?? "");
        if (name.startsWith(NODE_STEP_PREFIX)) {
          lane.end = t;
          break;
        }
        const key = `${lane.nodeId}|${text(p.idempotency_key) || name}`;
        const seg = open.get(key);
        if (seg) {
          seg.end = t;
          seg.status = text(p.status) || "complete";
          open.delete(key);
        }
        break;
      }
      case "tool.call": {
        const dur = num(p.duration_ms);
        lane.tools.push({ seq: e.seq, t, dur, label: text(p.tool) || text(p.result_summary) || "tool call" });
        end = Math.max(end, t + dur);
        break;
      }
      case "llm.call": {
        const dur = num(p.latency_ms);
        lane.models.push({
          seq: e.seq, t, dur,
          label: [text(p.role), text(p.model_id)].filter(Boolean).join(" · ") || "model call",
          tokensIn: num(p.tokens_in), tokensOut: num(p.tokens_out),
        });
        end = Math.max(end, t + dur);
        break;
      }
      case "verifier.result": {
        const checks = Object.entries((p.checks ?? {}) as Record<string, unknown>)
          .map(([k, v]) => [k, String(v)] as [string, string])
          .sort(([a], [b]) => a.localeCompare(b));
        lane.checks.push({ seq: e.seq, t, claim: text(p.claim_id), checks });
        break;
      }
      case "finding.emitted":
        lane.findings.push({ seq: e.seq, t, label: text(p.finding_id) });
        break;
      case "gate.fired":
        lane.gates.push({ seq: e.seq, t, label: `${text(p.rule_id)} · ${text(p.effect)}` });
        break;
    }
  }
  // A node that finished closes every inner step still open at that moment.
  for (const lane of lanes.values()) {
    if (lane.end !== null) for (const s of lane.steps) if (s.end === null) s.end = lane.end;
  }
  return { lanes: [...lanes.values()], end, origin };
}

/** Columns for the line diagram: a lane sits one column after the furthest lane it starts from. */
export function laneDepths(lanes: readonly Lane[]): Map<string, number> {
  const ids = new Set(lanes.map((l) => l.nodeId));
  const byId = new Map(lanes.map((l) => [l.nodeId, l]));
  const depth = new Map<string, number>();
  const visit = (id: string, seen: Set<string>): number => {
    const known = depth.get(id);
    if (known !== undefined) return known;
    if (seen.has(id)) return 0; // a cycle in recorded edges: stop rather than loop
    seen.add(id);
    const lane = byId.get(id);
    const parents = (lane?.from ?? []).filter((f) => ids.has(f));
    const d = parents.length ? Math.max(...parents.map((f) => visit(f, seen) + 1)) : 0;
    depth.set(id, d);
    return d;
  };
  for (const l of lanes) visit(l.nodeId, new Set());
  return depth;
}

/** A readable tick step (ms) for a span, aiming at about six ticks. */
export function tickStep(spanMs: number): number {
  const raw = Math.max(spanMs, 1) / 6;
  const pow = 10 ** Math.floor(Math.log10(raw));
  for (const m of [1, 2, 2.5, 5, 10]) if (raw <= m * pow) return m * pow;
  return 10 * pow;
}

export function formatMs(v: number): string {
  if (v < 1000) return `${Math.round(v)} ms`;
  if (v < 60_000) return `${(v / 1000).toFixed(v < 10_000 ? 2 : 1)} s`;
  const m = Math.floor(v / 60_000);
  return `${m} min ${Math.round((v % 60_000) / 1000)} s`;
}
