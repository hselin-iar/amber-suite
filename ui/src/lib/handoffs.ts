/**
 * Coordinator timed handoff extraction and status helpers derived from recorded RunEvents.
 * Uses stable handoff_id and edge_id values from events rather than guessing by chronological order.
 */
import type { GateView } from "@/components/ask/Gates";
import type { RunEvent } from "@/contract";

export type HandoffVerdict = "released" | "denied";

export interface TimedGateEntry extends GateView {
  runId: string;
}

export interface HandoffResolution {
  verdict: HandoffVerdict;
  decisionSource?: string;
}

export interface ExtractedHandoffs {
  timed: TimedGateEntry[];
  runByHandoff: Map<string, string>;
  resolvedByEdge: Map<string, HandoffResolution>;
  resolvedByHandoff: Map<string, HandoffResolution>;
}

export function extractTimedGates(
  events: readonly RunEvent[],
  verdicts: Record<string, HandoffVerdict>,
): ExtractedHandoffs {
  const resolvedByEdge = new Map<string, HandoffResolution>();
  const resolvedByHandoff = new Map<string, HandoffResolution>();

  for (const event of events) {
    if (event.kind !== "handoff.scheduled" && event.kind !== "handoff.denied") continue;
    const p = event.payload as Record<string, unknown>;
    const verdict: HandoffVerdict = event.kind === "handoff.denied" ? "denied" : "released";
    const resolution: HandoffResolution = {
      verdict,
      decisionSource: typeof p.decision_source === "string" ? p.decision_source : undefined,
    };
    if (event.edge_id) resolvedByEdge.set(event.edge_id, resolution);
    if (typeof p.handoff_id === "string") resolvedByHandoff.set(p.handoff_id, resolution);
  }

  const timed: TimedGateEntry[] = [];
  const runByHandoff = new Map<string, string>();

  for (const event of events) {
    if (event.kind !== "handoff.requested") continue;
    const p = event.payload as Record<string, unknown>;
    const hid = p.handoff_id;
    if (typeof hid !== "string" || Number(p.review_seconds) !== 5 || runByHandoff.has(hid)) continue;
    runByHandoff.set(hid, event.run_id);

    const resolved =
      (event.edge_id ? resolvedByEdge.get(event.edge_id) : undefined) ??
      resolvedByHandoff.get(hid);
    const localVerdict = verdicts[hid] ?? null;
    const finalVerdict = resolved?.verdict ?? localVerdict;
    const from = typeof p.source_specialist === "string"
      ? p.source_specialist
      : event.specialist ?? "A specialist";
    const to = typeof p.target_specialist === "string" ? p.target_specialist : "another specialist";

    timed.push({
      runId: event.run_id,
      handoffId: hid,
      question: `${from} asks ${to}`,
      verdict: finalVerdict,
      timed: true,
      deadlineAt: typeof p.deadline_at === "string" ? p.deadline_at : null,
      reviewSeconds: 5,
      decisionSource: resolved?.decisionSource ?? (localVerdict ? "operator" : null),
      sourceSpecialist: from,
      targetSpecialist: to,
    });
  }

  return { timed, runByHandoff, resolvedByEdge, resolvedByHandoff };
}
