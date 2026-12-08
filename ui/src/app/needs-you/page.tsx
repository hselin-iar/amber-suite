"use client";
/** Needs you: every open item on the runs this desk follows, answerable inline. */
import { useSearchParams } from "next/navigation";
import { Suspense, useMemo } from "react";
import type { Envelope } from "@/contract";
import { ContinueAnswers } from "@/components/ContinueAnswers";
import { ItemContext } from "@/components/ItemContext";
import { continueWith } from "@/lib/answers";
import { SitRep, type SitCell } from "@/components/Intel";
import { asksSomething, countdown, NeedsYouInbox } from "@/components/NeedsYouInbox";
import { Loading } from "@/components/Notices";
import { postControl, uploadDocument, useResults, useRunResultIds } from "@/lib/api";
import { prioritizeChatItems } from "@/lib/needs-you";
import { fold } from "@/lib/reducer";
import { inboxItemsOf, resultIdsOf } from "@/lib/run-data";
import { resumeRun, useEventStore, useRunStreams } from "@/lib/sse";

export default function NeedsYouPage() {
  return (
    <Suspense fallback={<main className="page"><Loading label="Loading" /></main>}>
      <NeedsYou />
    </Suspense>
  );
}

function NeedsYou() {
  const params = useSearchParams();
  const recent = useEventStore((s) => s.recent);
  const streams = useRunStreams(recent);
  const allEvents = useMemo(() => Object.values(streams).flatMap((s) => s.events), [streams]);
  const held = useRunResultIds(recent);
  const results = useResults([...new Set([...resultIdsOf(allEvents), ...held])]);
  const envelopes = results.map((r) => r.data).filter((x): x is Envelope => x !== undefined);
  const allItems = recent.flatMap((id) => {
    const events = streams[id]?.events ?? [];
    return inboxItemsOf(id, events, fold(events, { runId: id }), envelopes).filter(asksSomething);
  });
  const selected = params.get("item");
  const queue = prioritizeChatItems(allItems, envelopes);
  const linked = selected && allItems.find((item) => item.open_item_id === selected);
  const items = linked && !queue.some((item) => item.open_item_id === selected)
    ? [...queue, linked] : queue;
  const openItems = queue.filter((i) => i.state === "open");
  const open = openItems.length;
  const blocking = openItems.filter((i) => i.blocking).length;
  const overdue = openItems.filter((i) => countdown(i.deadline, new Date()).late).length;
  const roles = new Set(openItems.map((i) => i.owner_role));
  const answered = items.filter((i) => i.state === "answered").length;
  const cells: SitCell[] = [
    { id: "open", label: "Open", value: open, unit: open === 1 ? "item" : "items", sub: `across ${recent.length} run${recent.length === 1 ? "" : "s"}, ${roles.size} owner role${roles.size === 1 ? "" : "s"}` },
    { id: "blocking", label: "Blocking", value: blocking, status: blocking > 0 ? "blocking" : "ok", statusLabel: blocking > 0 ? "a specialist is waiting" : "none blocking", sub: "Blocking items hold a run at needs you" },
    { id: "overdue", label: "Overdue", value: overdue, status: overdue > 0 ? "expired" : "ok", statusLabel: overdue > 0 ? "past deadline" : "none overdue", sub: "Calendar days against each item's deadline" },
    { id: "answered", label: "Answered", value: answered, sub: "Each is recorded as a decision with your name" },
  ];
  return (
    <main className="page">
      <header className="page-head">
        <div>
          <h1>Needs you</h1>
          <p className="sub">
            Where a specialist was not sure enough to answer, it stopped and asked. Grouped by owner role, with blockers and earlier deadlines first. Each answer is recorded by the coordinator as a HumanDecision.
          </p>
        </div>
      </header>
      <SitRep label="Needs you situation" cells={cells} />
      <ContinueAnswers />
      <NeedsYouInbox
        items={items}
        onUpload={(file) => uploadDocument(file)}
        initialOpen={params.get("item")}
        itemLink={(item) => <ItemContext runId={item.run_id} findingIds={item.finding_ids} envelopes={envelopes} />}
        onAnswer={async (item, answer) => {
          const res = await postControl({
            command: "answer_open_item",
            run_id: item.run_id,
            args: { open_item_id: item.open_item_id, answer },
          });
          resumeRun(item.run_id);
          if (res.state === "applied") continueWith(item, answer);
          return res;
        }}
      />
    </main>
  );
}
