/**
 * Joins for one run's views: the live stream, its folded state, the stored results its findings
 * point to (`finding_ref` = `<result_id>#<finding_id>`), and the open items as the inbox shows them.
 * Lookups and joins only; no domain value is derived.
 */
import { useMemo } from "react";
import type { Envelope, Evidence, Finding, RunEvent } from "@/contract";
import type { InboxItem } from "@/components/NeedsYouInbox";
import { useResults } from "./api";
import { evidenceHref, splitFindingRef } from "./links";
import type { RunState } from "./reducer";
import { useRunState, useRunStream, type RunStream } from "./sse";

type P = Record<string, unknown>;

export interface FindingRow {
  finding: Finding;
  resultId: string;
  envelope: Envelope;
  evidence: Evidence[];
}

/** A finding the stream announced whose stored result the API did not return. */
export interface UnreadFinding {
  findingId: string;
  resultId: string;
  reason: string;
}

export interface RunData {
  stream: RunStream;
  state: RunState;
  live: RunState;
  envelopes: Envelope[];
  findings: FindingRow[];
  inbox: InboxItem[];
  unread: UnreadFinding[];
  loadingResults: boolean;
}

export function resultIdsOf(events: RunEvent[]): string[] {
  const ids = new Set<string>();
  for (const e of events) {
    if (e.kind !== "finding.emitted") continue;
    const ref = splitFindingRef(String((e.payload as P).finding_ref ?? ""));
    if (ref) ids.add(ref.resultId);
  }
  return [...ids];
}

export function inboxItemsOf(runId: string, events: RunEvent[], state: RunState, envelopes: Envelope[]): InboxItem[] {
  const fromEnvelope = new Map(envelopes.flatMap((env) => env.open_items.map((o) => [o.open_item_id, o] as const)));
  return events
    .filter((e) => e.kind === "open_item.created")
    .map((e) => {
      const p = e.payload as P;
      const id = String(p.open_item_id);
      const env = fromEnvelope.get(id);
      return {
        open_item_id: id,
        run_id: runId,
        reason_code: String(p.reason_code),
        owner_role: String(p.owner_role),
        blocking: Boolean(p.blocking),
        deadline: (p.deadline as string | null) ?? null,
        question: env?.question ?? null,
        needed: env?.needed ?? null,
        answer_schema: (p.answer_schema as InboxItem["answer_schema"]) ?? null,
        finding_ids: (p.finding_ids as string[]) ?? [],
        state: state.open_items[id]?.state ?? "open",
      };
    });
}

export function findingRowsOf(envelopes: Envelope[], findingIds: string[]): FindingRow[] {
  const rows: FindingRow[] = [];
  for (const env of envelopes) {
    const evById = new Map(env.evidence.map((ev) => [ev.evidence_id, ev]));
    for (const f of env.findings) {
      if (findingIds.length > 0 && !findingIds.includes(f.finding_id)) continue;
      rows.push({
        finding: f,
        resultId: env.result_id,
        envelope: env,
        evidence: f.evidence_ids.map((id) => evById.get(id)).filter((x): x is Evidence => x !== undefined),
      });
    }
  }
  return rows;
}

export function evidenceLink(row: FindingRow, ev: Evidence): string {
  return evidenceHref(row.resultId, ev, row.finding.finding_id);
}

export function useRunData(runId: string, atSeq?: number | null): RunData {
  const stream = useRunStream(runId);
  const live = useRunState(runId, stream.events);
  const state = useRunState(runId, stream.events, atSeq ?? undefined);
  const resultIds = useMemo(() => resultIdsOf(stream.events), [stream.events]);
  const results = useResults(resultIds);
  const envelopes = results.map((r) => r.data).filter((x): x is Envelope => x !== undefined);
  const envKey = envelopes.map((e) => e.result_id).join("|");
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const stableEnvelopes = useMemo(() => envelopes, [envKey]);
  const findings = useMemo(() => findingRowsOf(stableEnvelopes, state.findings), [stableEnvelopes, state.findings]);
  const inbox = useMemo(
    () => inboxItemsOf(runId, stream.events, live, stableEnvelopes),
    [runId, stream.events, live, stableEnvelopes],
  );
  const failed = new Map(
    results.flatMap((r, i) => (r.error ? [[resultIds[i]!, (r.error as Error).message] as const] : [])),
  );
  const unread: UnreadFinding[] = stream.events
    .filter((e) => e.kind === "finding.emitted")
    .map((e) => splitFindingRef(String((e.payload as P).finding_ref ?? "")))
    .filter((r): r is { resultId: string; findingId: string } => r !== null && failed.has(r.resultId))
    .map((r) => ({ ...r, reason: failed.get(r.resultId)! }));
  return {
    stream,
    state,
    live,
    envelopes: stableEnvelopes,
    findings,
    inbox,
    unread,
    loadingResults: results.some((r) => r.isLoading),
  };
}
