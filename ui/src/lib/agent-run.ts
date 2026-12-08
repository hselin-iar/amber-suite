/**
 * What one agent's recorded run looks like from outside: its marks on one time scale, its tally and
 * its last action in words. Reads recorded events only; computes no domain value.
 */
import type { RunEvent } from "@/contract";
import { checkStatuses } from "./checks";
import { toolShort } from "./specialists";

export type Lane = "model" | "tools" | "checks" | "found";
export const LANES: [Lane, string][] = [["model", "Model"], ["tools", "Tools"], ["checks", "Checks"], ["found", "Found"]];

export interface Mark {
  seq: number;
  lane: Lane;
  /** start and length as percentages of the run's recorded span */
  left: number;
  width: number;
  label: string;
  /** a failure, or something waiting for a person */
  tone?: "bad" | "warn";
}

export interface AgentRunView {
  marks: Mark[];
  /** 0 when no time passed between the records (a fixed clock): marks are then spaced in order */
  spanMs: number;
  /** model ids with the number of calls each took */
  models: [string, number][];
  toolCalls: number;
  modelCalls: number;
  checks: number;
  checksFailed: number;
  findings: number;
  asks: number;
  /** the latest recorded action, in words */
  doing: string | null;
}

type P = Record<string, unknown>;
const num = (v: unknown) => (typeof v === "number" && v > 0 ? v : 0);
const words = (v: unknown) => String(v ?? "").replace(/_/g, " ");
const short = (ms: number) => (ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`);

export function agentRunView(events: readonly RunEvent[]): AgentRunView {
  const view: AgentRunView = {
    marks: [], spanMs: 0, models: [], toolCalls: 0, modelCalls: 0, checks: 0, checksFailed: 0, findings: 0, asks: 0, doing: null,
  };
  const models = new Map<string, number>();
  const raw: (Omit<Mark, "left" | "width"> & { from: number; ms: number })[] = [];
  let first = Infinity;
  let last = -Infinity;
  for (const e of events) {
    const p = e.payload as P;
    const at = Date.parse(e.ts);
    // a call is recorded when it returns, so it started its own duration earlier
    const ms = e.kind === "tool.call" ? num(p.duration_ms) : e.kind === "llm.call" ? num(p.latency_ms) : 0;
    if (Number.isFinite(at)) {
      first = Math.min(first, at - ms);
      last = Math.max(last, at);
    }
    const mark = (lane: Lane, label: string, tone?: Mark["tone"]) => {
      if (Number.isFinite(at)) raw.push({ seq: e.seq, lane, label, tone, from: at - ms, ms });
    };
    if (e.kind === "llm.call") {
      view.modelCalls += 1;
      const id = String(p.model_id ?? "model");
      models.set(id, (models.get(id) ?? 0) + 1);
      mark("model", `${id} · ${short(ms)}`);
      view.doing = `Asked ${id}`;
    } else if (e.kind === "tool.call") {
      view.toolCalls += 1;
      const tool = words(toolShort(String(p.tool ?? "")));
      mark("tools", `${tool} · ${short(ms)}${p.error ? " · failed" : ""}`, p.error ? "bad" : undefined);
      view.doing = `Used ${tool}`;
    } else if (e.kind === "verifier.result") {
      const results = Object.entries(checkStatuses(p.checks));
      const failed = results.filter(([, v]) => v === "fail").length;
      view.checks += results.length;
      view.checksFailed += failed;
      mark("checks", results.map(([k, v]) => `${k} ${v}`).join(", ") || "no check recorded", failed > 0 ? "bad" : undefined);
      view.doing = "Checked a claim against its source";
    } else if (e.kind === "finding.emitted") {
      view.findings += 1;
      mark("found", `finding ${String(p.finding_id ?? "")}`);
      view.doing = "Recorded a finding";
    } else if (e.kind === "open_item.created") {
      view.asks += 1;
      mark("found", `asked for a person · ${words(p.reason_code)}`, "warn");
      view.doing = "Asked for a person";
    } else if (e.kind === "step.started" && !String(p.step_name ?? "").startsWith("node:")) {
      view.doing = `Working on ${words(p.step_name)}`;
    }
  }
  view.spanMs = last > first ? last - first : 0;
  const scale = view.spanMs || 1;
  view.marks = raw.map(({ from, ms, ...m }, i) =>
    view.spanMs
      ? { ...m, left: ((from - first) / scale) * 100, width: (ms / scale) * 100 }
      : { ...m, left: (i / raw.length) * 100, width: 70 / raw.length },
  );
  view.models = [...models];
  return view;
}
