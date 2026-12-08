"use client";
/**
 * What one turn's runs need from the handler (gates and open items), gathered under the answer
 * and closed until asked for. The coordinator records every decision; nothing is decided here.
 */
import { ChevronRight, Hand } from "lucide-react";
import { useMemo } from "react";
import { Gates, type GateView } from "@/components/ask/Gates";
import { ItemContext } from "@/components/ItemContext";
import { asksSomething, NeedsYouInbox } from "@/components/NeedsYouInbox";
import type { Envelope } from "@/contract";
import { continueWith } from "@/lib/answers";
import { continueChatHandoff, postControl, uploadDocument, useResults, useRunResultIds } from "@/lib/api";
import { prioritizeChatItems } from "@/lib/needs-you";
import { fold } from "@/lib/reducer";
import { inboxItemsOf, resultIdsOf } from "@/lib/run-data";
import { resumeRun, useRunStreams } from "@/lib/sse";

const POLICY = "POLICY_DECISION_NEEDED";
const VISIBLE_ACTIONS = 5;
type Verdict = "released" | "denied";

interface Props {
  runIds: string[];
  resultIds: string[];
  verdicts: Record<string, Verdict>;
  onVerdict: (handoffId: string, verdict: Verdict) => void;
  onContinued: (result: Envelope, earlierFindingIds: Set<string>, earlierOpenItemIds: Set<string>) => void;
}

export function TurnAsks(p: Props) {
  return p.runIds.length === 0 ? null : <Asks {...p} />;
}

function Asks({ runIds, resultIds, verdicts, onVerdict, onContinued }: Props) {
  const streams = useRunStreams(runIds);
  const events = useMemo(() => Object.values(streams).flatMap((s) => s.events), [streams]);
  const held = useRunResultIds(runIds);
  const envelopes = useResults([...new Set([...resultIds, ...resultIdsOf(events), ...held])])
    .map((r) => r.data)
    .filter((x): x is Envelope => x !== undefined);

  const items = prioritizeChatItems(runIds.flatMap((id) => {
    const own = streams[id]?.events ?? [];
    return inboxItemsOf(id, own, fold(own, { runId: id }), envelopes)
      .filter((i) =>
        i.reason_code !== POLICY && asksSomething(i)
        && (i.state !== "open" || (i.answer_schema !== null && typeof i.answer_schema === "object")));
  }), envelopes);
  const open = items.filter((item) => item.state === "open");
  const visible = open.slice(0, VISIBLE_ACTIONS);
  const other = items.filter((item) => !visible.includes(item));
  const gateRun = new Map<string, string>();
  const gates: GateView[] = envelopes.flatMap((env) =>
    env.open_items
      .filter((o) => o.reason_code === POLICY)
      .flatMap((o) => {
        const hid = o.needed.split(" ").pop() ?? "";
        if (!hid.startsWith("H-") || gateRun.has(hid) || !runIds.includes(env.run.run_id)) return [];
        gateRun.set(hid, env.run.run_id);
        return [{ handoffId: hid, question: o.question, verdict: verdicts[hid] ?? null }];
      }),
  );
  const timed: GateView[] = [];
  const resolvedEdges = new Set(events.flatMap((event) =>
    event.kind === "handoff.scheduled" || event.kind === "handoff.denied" ? [event.edge_id] : []));
  for (const event of events) {
    if (event.kind !== "handoff.requested" || resolvedEdges.has(event.edge_id)) continue;
    const payload = event.payload as Record<string, unknown>;
    const hid = payload.handoff_id;
    if (typeof hid !== "string" || payload.review_seconds !== 5 || gateRun.has(hid) || verdicts[hid]) continue;
    gateRun.set(hid, event.run_id);
    timed.push({ handoffId: hid, question: `${event.specialist ?? "A specialist"} asks ${String(payload.target_specialist)}`, verdict: null, timed: true });
  }
  const waiting = items.filter((i) => i.state === "open").length + gates.filter((g) => g.verdict === null).length;
  if (items.length + gates.length + timed.length === 0) return null;

  const decide = async (hid: string, command: "approve_handoff" | "deny_handoff") => {
    const runId = gateRun.get(hid)!;
    const res = await postControl({ command, run_id: runId, args: { handoff_id: hid } });
    const already = /already (released|denied)/.exec(res.reason ?? "");
    const verdict = res.state === "applied"
      ? (command === "approve_handoff" ? "released" : "denied")
      : already?.[1] as Verdict | undefined;
    if (verdict === "released" && !timed.some((gate) => gate.handoffId === hid) && (res.detail.live === false || already)) {
      const result = await continueChatHandoff(hid);
      onContinued(
        result,
        new Set(envelopes.flatMap((env) => env.findings.map((f) => f.finding_id))),
        new Set(envelopes.flatMap((env) => env.open_items.map((item) => item.open_item_id))),
      );
    }
    if (verdict) onVerdict(hid, verdict);
    resumeRun(runId);
    return verdict && already ? { state: "applied", reason: null } : res;
  };

  const inbox = (shown: typeof items) => (
    <NeedsYouInbox
      continues
      items={shown}
      onUpload={(file) => uploadDocument(file)}
      itemLink={(item) => <ItemContext runId={item.run_id} findingIds={item.finding_ids} envelopes={envelopes} showRun={false} />}
      onAnswer={async (item, answer) => {
        const res = await postControl({ command: "answer_open_item", run_id: item.run_id, args: { open_item_id: item.open_item_id, answer } });
        resumeRun(item.run_id);
        if (res.state === "applied") continueWith(item, answer);
        return res;
      }}
    />
  );

  return (
    <>
    {timed.length > 0 && <div aria-label="Pending handoffs"><Gates gates={timed} onVerdict={decide} /></div>}
    {(items.length > 0 || gates.length > 0) && <details className="group/asks w-full rounded-lg border bg-card/50">
      <summary className="flex cursor-pointer list-none items-center gap-2 px-3 py-2 text-sm">
        <Hand className="size-4 text-muted-foreground" aria-hidden="true" />
        <span className="font-medium">Needs you</span>
        <span className="text-xs text-muted-foreground">
          {waiting} waiting
        </span>
        <ChevronRight className="ml-auto size-4 text-muted-foreground transition-transform group-open/asks:rotate-90" aria-hidden="true" />
      </summary>
      <section className="flex flex-col gap-3 border-t p-3" aria-label="Needs you">
        {gates.length > 0 && <Gates gates={gates} onVerdict={decide} />}
        {visible.length > 0 && inbox(visible)}
        {other.length > 0 && (
          <details>
            <summary className="cursor-pointer text-sm">More items ({other.length})</summary>
            {inbox(other)}
          </details>
        )}
      </section>
    </details>}
    </>
  );
}
