"use client";
/** Needs you: every open item on the runs this desk follows, answerable inline. */
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useMemo } from "react";
import type { Envelope } from "@/contract";
import { NeedsYouInbox } from "@/components/NeedsYouInbox";
import { Loading } from "@/components/Notices";
import { postControl, useResults } from "@/lib/api";
import { runHref } from "@/lib/links";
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
  const results = useResults(resultIdsOf(allEvents));
  const envelopes = results.map((r) => r.data).filter((x): x is Envelope => x !== undefined);
  const items = recent.flatMap((id) => {
    const events = streams[id]?.events ?? [];
    return inboxItemsOf(id, events, fold(events, { runId: id }), envelopes);
  });
  const open = items.filter((i) => i.state === "open").length;
  return (
    <main className="page">
      <header className="page-head">
        <div>
          <h1>Needs you</h1>
          <p className="sub">
            {open} open item{open === 1 ? "" : "s"} across {recent.length} run{recent.length === 1 ? "" : "s"}, grouped by
            owner role, soonest deadline first. Each answer is recorded by the coordinator as a HumanDecision.
          </p>
        </div>
      </header>
      <NeedsYouInbox
        items={items}
        initialOpen={params.get("item")}
        itemLink={(item) => (
          <span className="note">
            from run <Link href={runHref(item.run_id)} className="mono">{item.run_id}</Link>
            {item.finding_ids.length > 0 && <> · about {item.finding_ids.map((f) => <code key={f}>{f} </code>)}</>}
          </span>
        )}
        onAnswer={async (item, answer) => {
          const res = await postControl({
            command: "answer_open_item",
            run_id: item.run_id,
            args: { open_item_id: item.open_item_id, answer },
          });
          resumeRun(item.run_id);
          return res;
        }}
      />
    </main>
  );
}
