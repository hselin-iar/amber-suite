"use client";
/** Trace inspector: every event of one run in order, filterable by node, deep-linkable by step. */
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useMemo, useState } from "react";
import { Loading } from "@/components/Notices";
import { ReplayScrubber } from "@/components/ReplayScrubber";
import { StatusChip } from "@/components/StatusChip";
import { TraceTimeline } from "@/components/TraceTimeline";
import { evidenceHref, runHref, splitFindingRef, traceHref } from "@/lib/links";
import { useRunData } from "@/lib/run-data";

export default function TracePage() {
  return (
    <Suspense fallback={<main className="page"><Loading label="Loading trace" /></main>}>
      <Trace />
    </Suspense>
  );
}

function Trace() {
  const { id } = useParams<{ id: string }>();
  const runId = decodeURIComponent(id);
  const params = useSearchParams();
  const router = useRouter();
  const node = params.get("node");
  const step = params.get("step");
  const [kind, setKind] = useState(params.get("kind") ?? "");
  const [atSeq, setAtSeq] = useState<number | null>(null);
  const data = useRunData(runId, atSeq);
  const { stream, state } = data;
  const events = useMemo(
    () =>
      stream.events.filter(
        (e) =>
          (!node || e.node_id === node) &&
          (!kind || e.kind.startsWith(kind)) &&
          (atSeq === null || e.seq <= atSeq),
      ),
    [stream.events, node, kind, atSeq],
  );
  const kinds = [...new Set(stream.events.map((e) => e.kind.split(".")[0]!))];
  return (
    <main className="page">
      <header className="page-head">
        <div>
          <h1>Trace</h1>
          <p className="sub">
            <Link href={runHref(runId)} className="mono">{runId}</Link> · {stream.events.length} events
            {node && <> · node <code>{node}</code> (<Link href={traceHref(runId)}>all nodes</Link>)</>}
          </p>
        </div>
        <div className="tools">
          <StatusChip status={state.paused ? "paused" : state.status} />
          <label className="sr-only" htmlFor="kind">Event kind</label>
          <select id="kind" className="input" value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="">all kinds</option>
            {kinds.map((k) => <option key={k} value={k}>{k}.*</option>)}
          </select>
        </div>
      </header>
      <ReplayScrubber events={stream.events} value={atSeq} onChange={setAtSeq} />
      {stream.events.length === 0 ? (
        <Loading label="Waiting for events" rows={5} />
      ) : (
        <TraceTimeline
          events={events}
          selectedSeq={step ? Number(step) : null}
          onSelect={(e) => router.replace(traceHref(runId, { step: e.seq, node: node ?? undefined }))}
          findingLink={(fid, ref) => {
            const split = splitFindingRef(ref);
            const row = data.findings.find((r) => r.finding.finding_id === fid);
            const ev = row?.evidence[0];
            return split && ev ? <> · <Link href={evidenceHref(split.resultId, ev, fid)}>open evidence</Link></> : null;
          }}
        />
      )}
    </main>
  );
}
