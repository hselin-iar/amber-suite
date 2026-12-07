"use client";
/**
 * The inside of one specialist step in the working log: how its run ended, the tasks it recorded
 * and its findings, with links to the full run and trace. Route-level hooks supply the data.
 */
import Link from "next/link";
import type { EvidenceTarget } from "@/components/ask/EvidencePane";
import { FindingsArtifact, type VerifierMap } from "@/components/ask/FindingsArtifact";
import { WorkLog } from "@/components/ask/WorkLog";
import { Loading } from "@/components/Notices";
import { StatusChip } from "@/components/StatusChip";
import type { Envelope } from "@/contract";
import { useResults } from "@/lib/api";
import { checkStatuses } from "@/lib/checks";
import { runHref, traceHref } from "@/lib/links";
import { useRunData } from "@/lib/run-data";

export function RunDetail({ runId, resultIds, onOpenEvidence }: {
  runId: string; resultIds: string[]; onOpenEvidence: (t: EvidenceTarget) => void;
}) {
  const data = useRunData(runId);
  const roots = useResults(resultIds).map((q) => q.data).filter((e): e is Envelope => e !== undefined);
  const { stream, state } = data;
  if (stream.events.length === 0) {
    return stream.connection === "closed"
      ? <p className="text-muted-foreground">Nothing recorded for this run.</p>
      : <Loading label="Waiting for the first recorded step" rows={1} />;
  }
  const summary = roots.find((e) => e.run.run_id === runId)?.summary;
  const verifier: VerifierMap = {};
  for (const e of stream.events) {
    if (e.kind !== "verifier.result") continue;
    const pl = e.payload as { finding_id?: string; checks?: unknown };
    if (pl.finding_id) verifier[pl.finding_id] = { ...(verifier[pl.finding_id] ?? {}), ...checkStatuses(pl.checks) };
  }
  const finished = stream.events.some((e) => e.kind === "run.finished");
  return (
    <section className="flex flex-col gap-2" aria-label={`Run ${runId}`}>
      <p className="flex flex-wrap items-center gap-2">
        <StatusChip status={state.status} />
        {summary && <span className="text-muted-foreground">{summary}</span>}
      </p>
      <WorkLog bare runId={runId} events={stream.events} state={state} live={!finished} />
      {data.findings.length + data.unread.length > 0 && (
        <details>
          <summary className="cursor-pointer text-muted-foreground hover:text-foreground">
            {state.findings.length} finding{state.findings.length === 1 ? "" : "s"}
          </summary>
          <div className="mt-2">
            <FindingsArtifact rows={data.findings} unread={data.unread} stale={state.stale} verifier={verifier} onOpenEvidence={onOpenEvidence} />
          </div>
        </details>
      )}
      <p className="flex gap-3 text-[11px] text-muted-foreground">
        <Link className="hover:underline" href={runHref(runId)}>Full run view</Link>
        <Link className="hover:underline" href={traceHref(runId)}>Trace</Link>
      </p>
    </section>
  );
}
