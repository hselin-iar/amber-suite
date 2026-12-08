/**
 * fold(events) -> RunState: the run's console state from its event stream.
 *
 * A line-for-line port of `src/amber/core/events/reducer.py` (DOC3-overall §3.9). Both sides are
 * golden-tested against the same JSON files in `fixtures/events/` (`{"events", "state"}`), so a
 * rule changed on one side and not the other fails a test on that side. Keep the rules in step:
 * - events apply in `seq` order; an event with `seq <= last_seq` is ignored (resume overlap);
 * - a node's coordinator step (`step_name` starting `node:`) moves the node to `running` and, on
 *   `step.finished`, to the payload's `status`; any other step only counts against its node;
 * - `run.paused` / `run.resumed` flip `paused`; `run.finished` sets the terminal `status`.
 * The state is plain JSON. Nothing here derives a domain value; it only books what was emitted.
 */
import type { BudgetRemaining, RunEvent } from "@/contract";

export const NODE_STEP_PREFIX = "node:";

export interface NodeState {
  specialist: string | null;
  tool: string | null;
  depends_on: string[];
  budget_max: Record<string, unknown>;
  status: string;
  steps_started: number;
  steps_finished: number;
  budget_remaining: BudgetRemaining | null;
}

export interface EdgeState {
  edge_id: string;
  from: string;
  to: string;
  kind: string;
}

export interface HandoffState {
  target_specialist: string;
  tool: string;
  reason_code: string;
  mode: string;
  from_node: string | null;
  state: string;
  handoff_id?: string;
  decision_source?: string;
  deadline_at?: string;
}

export interface OpenItemState {
  reason_code: string;
  blocking: boolean;
  owner_role: string;
  finding_ids: string[];
  state: "open" | "answered" | "expired";
}

export interface ControlState {
  command: string;
  state: string;
  reason: string | null;
}

export interface RunCounts {
  steps: number;
  llm_calls: number;
  tool_calls: number;
  tokens_in: number;
  tokens_out: number;
}

export interface RunState {
  run_id: string;
  status: string;
  paused: boolean;
  last_seq: number;
  size: string | null;
  mode: string | null;
  profile: { id: string; hash: string } | null;
  budgets: Record<string, unknown> | null;
  budget_remaining: BudgetRemaining | null;
  nodes: Record<string, NodeState>;
  edges: EdgeState[];
  handoffs: Record<string, HandoffState>;
  open_items: Record<string, OpenItemState>;
  findings: string[];
  stale: string[];
  controls: Record<string, ControlState>;
  counts: RunCounts;
}

export function initialState(runId: string): RunState {
  return {
    run_id: runId,
    status: "pending",
    paused: false,
    last_seq: 0,
    size: null,
    mode: null,
    profile: null,
    budgets: null,
    budget_remaining: null,
    nodes: {},
    edges: [],
    handoffs: {},
    open_items: {},
    findings: [],
    stale: [],
    controls: {},
    counts: { steps: 0, llm_calls: 0, tool_calls: 0, tokens_in: 0, tokens_out: 0 },
  };
}

type Payload = Record<string, unknown>;

// Values are stored as emitted (Python stores `p[...]` as is); only `step_name` is coerced, as there.
const str = (v: unknown): string => v as string;
const list = (v: unknown): string[] => [...(v as string[])];

function node(state: RunState, nodeId: string | null): NodeState | null {
  if (nodeId === null) return null;
  let n = state.nodes[nodeId];
  if (n === undefined) {
    n = {
      specialist: null,
      tool: null,
      depends_on: [],
      budget_max: {},
      status: "planned",
      steps_started: 0,
      steps_finished: 0,
      budget_remaining: null,
    };
    state.nodes[nodeId] = n;
  }
  return n;
}

function apply(state: RunState, e: RunEvent): void {
  const kind = e.kind;
  const p = e.payload as Payload;
  if (kind === "run.planned") {
    state.size = str(p.size);
    state.budgets = p.budgets as Record<string, unknown>;
    for (const raw of p.nodes as Payload[]) {
      const n = node(state, str(raw.node_id));
      if (n !== null) {
        n.specialist = str(raw.specialist);
        n.tool = str(raw.tool);
        n.depends_on = list(raw.depends_on);
        n.budget_max = raw.budget_max as Record<string, unknown>;
      }
    }
    const known = new Set(state.edges.map((edge) => edge.edge_id));
    for (const edge of p.edges as Payload[]) {
      if (!known.has(str(edge.edge_id))) {
        state.edges.push({
          edge_id: str(edge.edge_id),
          from: str(edge.from),
          to: str(edge.to),
          kind: str(edge.kind),
        });
      }
    }
  } else if (kind === "run.started") {
    state.status = "running";
    state.mode = str(p.mode);
    state.profile = { id: str(p.deployment_profile_id), hash: str(p.profile_hash) };
  } else if (kind === "run.paused") {
    state.paused = true;
  } else if (kind === "run.resumed") {
    state.paused = false;
  } else if (kind === "run.finished") {
    state.status = str(p.status);
    state.paused = false;
  } else if (kind === "step.started" || kind === "step.finished") {
    const n = node(state, e.node_id);
    const own = String(p.step_name).startsWith(NODE_STEP_PREFIX);
    if (kind === "step.started") {
      if (n !== null) {
        if (own) n.status = "running";
        else n.steps_started += 1;
      }
    } else {
      state.budget_remaining = p.budget_remaining as BudgetRemaining;
      if (n !== null) {
        if (own) {
          n.status = "status" in p ? str(p.status) : "complete";
        } else {
          n.steps_finished += 1;
          state.counts.steps += 1;
        }
        n.budget_remaining = p.budget_remaining as BudgetRemaining;
      }
    }
  } else if (kind === "budget.changed") {
    state.budget_remaining = p.budget_remaining as BudgetRemaining;
  } else if (kind === "llm.call") {
    state.counts.llm_calls += 1;
    state.counts.tokens_in += Math.trunc(Number(p.tokens_in)); // Python: int(...)
    state.counts.tokens_out += Math.trunc(Number(p.tokens_out));
  } else if (kind === "tool.call") {
    state.counts.tool_calls += 1;
  } else if (kind.startsWith("handoff.")) {
    const key = e.edge_id || `${str(p.target_specialist)}:${str(p.tool)}`;
    let entry = state.handoffs[key];
    if (entry === undefined) {
      entry = {
        target_specialist: str(p.target_specialist),
        tool: str(p.tool),
        reason_code: str(p.reason_code),
        mode: str(p.mode),
        from_node: e.node_id,
        state: "requested",
      };
      state.handoffs[key] = entry;
    }
    entry.state = kind.slice("handoff.".length);
    for (const extraKey of ["handoff_id", "decision_source", "deadline_at"] as const) {
      if (extraKey in p && typeof p[extraKey] === "string") {
        entry[extraKey] = p[extraKey];
      }
    }
  } else if (kind === "open_item.created") {
    state.open_items[str(p.open_item_id)] = {
      reason_code: str(p.reason_code),
      blocking: p.blocking as boolean,
      owner_role: str(p.owner_role),
      finding_ids: list(p.finding_ids),
      state: "open",
    };
  } else if (kind === "open_item.answered" || kind === "open_item.expired") {
    const item = state.open_items[str(p.open_item_id)];
    if (item !== undefined) item.state = kind === "open_item.answered" ? "answered" : "expired";
  } else if (kind === "finding.emitted") {
    const id = str(p.finding_id);
    if (!state.findings.includes(id)) state.findings.push(id);
  } else if (kind === "finding.stale") {
    const id = str(p.finding_id);
    const at = state.stale.indexOf(id);
    if (p.freshness_to !== "fresh" && at === -1) state.stale.push(id);
    else if (p.freshness_to === "fresh" && at !== -1) state.stale.splice(at, 1);
  } else if (kind.startsWith("control.")) {
    const id = str(p.command_id);
    let entry = state.controls[id];
    if (entry === undefined) {
      entry = { command: str(p.command), state: "requested", reason: null };
      state.controls[id] = entry;
    }
    entry.state = kind.slice("control.".length);
    if (kind === "control.rejected") entry.reason = str(p.reason);
  }
}

/** Fold a run's events (any order; duplicates ignored) into its state, up to `atSeq`. */
export function fold(
  events: readonly RunEvent[],
  opts: { runId?: string; atSeq?: number } = {},
): RunState {
  const ordered = [...events].sort((a, b) => a.seq - b.seq);
  const rid = opts.runId ?? ordered[0]?.run_id ?? "";
  const state = initialState(rid);
  for (const event of ordered) {
    if (event.run_id !== rid || event.seq <= state.last_seq) continue;
    if (opts.atSeq !== undefined && event.seq > opts.atSeq) break;
    apply(state, event);
    state.last_seq = event.seq;
  }
  return state;
}
