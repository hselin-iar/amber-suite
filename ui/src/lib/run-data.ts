/**
 * Joins for one run's views: the live stream, its folded state, the stored results its findings
 * point to (`finding_ref` = `<result_id>#<finding_id>`), and the open items as the inbox shows them.
 * Lookups and joins only; no domain value is derived.
 */
import { useMemo } from "react";
import type { Envelope, Evidence, Finding, RunEvent } from "@/contract";
import type { InboxItem } from "@/components/NeedsYouInbox";
import { useResults, useRunResultIds } from "./api";
import { readableStatements } from "./findings";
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

/** An item's wording for a person: a finding id becomes what that finding says. */
function inWords(envelopes: Envelope[]): (wording: string | null | undefined) => string | null {
  const rows = findingRowsOf(envelopes, []);
  const say = readableStatements(rows);
  const byId = new Map(rows.map((r) => [r.finding.finding_id, r.finding.statement]));
  // The reviewer names a finding and its check kind; a person needs to know what to do.
  const plain = (wording: string) =>
    wording.replace(
      /^A (?:decision on|person to look at|person to review) (.+) \([a-z_]+\)\.$/,
      "The reviewer could not confirm this reading. Open its source and check it: $1",
    );
  return (wording) =>
    (wording ? plain(wording) : wording)?.replace(/F-[A-Z0-9]{20,}/g, (id) => {
      const statement = byId.get(id);
      return statement ? `“${say(statement)}”` : id;
    }) ?? null;
}

/** The coordinator's approval gate sends no question through the API: say what it is. */
function gateQuestion(schema: unknown, findings: number): string | null {
  const choices = (schema as { enum?: unknown } | null)?.enum;
  if (!Array.isArray(choices) || !choices.includes("approve_handoff")) return null;
  const on = findings > 0 ? ` on ${findings} finding${findings === 1 ? "" : "s"}` : "";
  return `A follow-up check${on} is waiting for your go-ahead. Should it run? Release or deny it on the run page.`;
}

export function inboxItemsOf(runId: string, events: RunEvent[], state: RunState, envelopes: Envelope[]): InboxItem[] {
  const say = inWords(envelopes);
  const fromEnvelope = new Map(envelopes.flatMap((env) => env.open_items.map((o) => [o.open_item_id, o] as const)));
  const created = new Map(events.filter((e) => e.kind === "open_item.created").map((e) => [String((e.payload as P).open_item_id), e]));
  return [...created.values()]
    .map((e) => {
      const p = e.payload as P;
      const id = String(p.open_item_id);
      const env = fromEnvelope.get(id);
      return {
        open_item_id: id,
        run_id: runId,
        reason_code: String(p.reason_code),
        owner_role: String(p.owner_role),
        from_role: env?.from_role ?? e.specialist ?? null,
        specialist: e.specialist ?? null,
        blocking: Boolean(p.blocking),
        deadline: (p.deadline as string | null) ?? null,
        question: say(env?.question) ?? gateQuestion(p.answer_schema, ((p.finding_ids as string[]) ?? []).length),
        needed: say(env?.needed),
        answer_schema: (p.answer_schema as InboxItem["answer_schema"]) ?? null,
        finding_ids: (p.finding_ids as string[]) ?? [],
        state: state.open_items[id]?.state ?? "open",
      };
    });
}

/** One row per finding_id: copies within or across results collapse onto the best-cited one. */
export function findingRowsOf(envelopes: Envelope[], findingIds: string[]): FindingRow[] {
  const rows = new Map<string, FindingRow>();
  for (const env of envelopes) {
    const evById = new Map(env.evidence.map((ev) => [ev.evidence_id, ev]));
    for (const f of env.findings) {
      if (findingIds.length > 0 && !findingIds.includes(f.finding_id)) continue;
      const evidence = f.evidence_ids.map((id) => evById.get(id)).filter((x): x is Evidence => x !== undefined);
      const seen = rows.get(f.finding_id);
      if (!seen || evidence.length > seen.evidence.length) {
        rows.set(f.finding_id, { finding: f, resultId: env.result_id, envelope: env, evidence });
      }
    }
  }
  return [...rows.values()];
}

export function evidenceLink(row: FindingRow, ev: Evidence): string {
  return evidenceHref(row.resultId, ev, row.finding.finding_id);
}

export function useRunData(runId: string, atSeq?: number | null): RunData {
  const stream = useRunStream(runId);
  const live = useRunState(runId, stream.events);
  const state = useRunState(runId, stream.events, atSeq ?? undefined);
  const emitted = useMemo(() => resultIdsOf(stream.events), [stream.events]);
  const held = useRunResultIds([runId]);
  const resultIds = [...new Set([...emitted, ...held])];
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
  const shown = new Set(findings.map((r) => r.finding.finding_id));
  const unread: UnreadFinding[] = [
    ...new Map(
      stream.events
        .filter((e) => e.kind === "finding.emitted")
        .map((e) => splitFindingRef(String((e.payload as P).finding_ref ?? "")))
        .filter((r): r is { resultId: string; findingId: string } => r !== null && failed.has(r.resultId) && !shown.has(r.findingId))
        .map((r) => [r.findingId, { ...r, reason: failed.get(r.resultId)! }]),
    ).values(),
  ];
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
