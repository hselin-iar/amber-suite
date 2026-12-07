"use client";
/** What changed: findings that went stale and recomputed, from the runs' finding.* events. */
import { Upload } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense } from "react";
import { SitRep, type SitCell } from "@/components/Intel";
import { Empty, Loading, NotServed } from "@/components/Notices";
import { StatusChip } from "@/components/StatusChip";
import { RouteNotServed, useChanges } from "@/lib/api";
import { traceHref } from "@/lib/links";
import { useEventStore, useRunStreams } from "@/lib/sse";

type P = Record<string, unknown>;

export default function ChangesPage() {
  return (
    <Suspense fallback={<main className="page"><Loading label="Loading" /></main>}>
      <Changes />
    </Suspense>
  );
}

function Changes() {
  const params = useSearchParams();
  const only = params.get("run");
  const packageId = params.get("package");
  const recent = useEventStore((s) => s.recent);
  const runs = only ? [only] : recent;
  const streams = useRunStreams(runs);
  const pkg = useChanges(packageId);
  const rows = runs.flatMap((run) =>
    (streams[run]?.events ?? [])
      .filter((e) => e.kind === "finding.stale" || e.kind === "finding.recomputed" || e.kind === "revision.diffed")
      .map((e) => ({ run, e })),
  );
  const stale = rows.filter(({ e }) => e.kind === "finding.stale").length;
  const recomputed = rows.filter(({ e }) => e.kind === "finding.recomputed");
  const unchanged = recomputed.filter(({ e }) => (e.payload as P).early_cutoff).length;
  const cells: SitCell[] = [
    { id: "stale", label: "Went stale", value: stale, unit: "findings", status: stale > 0 ? "stale" : undefined, sub: "a source or an answer moved under them" },
    { id: "changed", label: "Recomputed, changed", value: recomputed.length - unchanged, unit: "findings", sub: "a new value is on the record" },
    { id: "cutoff", label: "Recomputed, unchanged", value: unchanged, unit: "findings", status: unchanged > 0 ? "pass" : undefined, statusLabel: unchanged > 0 ? "early cutoff" : undefined, sub: "dependants were not re-run" },
    { id: "runs", label: "Runs in view", value: runs.length },
  ];
  return (
    <main className="page">
      <header className="page-head">
        <div>
          <h1>What changed</h1>
          <p className="sub">Stale, recomputed and early-cutoff (unchanged) findings, in the order the runs recorded them.</p>
        </div>
        <div className="tools">
          <p className="unserved">
            <Upload size={12} aria-hidden="true" /> Inject revision: not served yet (no inject_revision control)
          </p>
        </div>
      </header>
      {packageId && pkg.error instanceof RouteNotServed && (
        <NotServed what="The package diff" route={`GET /v1/packages/${packageId}/changes`} />
      )}
      <SitRep label="Change situation" cells={cells} />
      {rows.length === 0 ? (
        <div className="sheet">
          <Empty title="No finding has changed on the runs in view.">
            A new document version or an answered open item makes its dependants stale; they recompute and appear here.
          </Empty>
        </div>
      ) : (
        <div className="ledger-scroll">
          <table className="ledger">
            <thead>
              <tr><th className="station">Finding</th><th>Change</th><th>Cause</th><th>Via</th><th>Event</th></tr>
            </thead>
            <tbody>
              {rows.map(({ run, e }) => {
                const p = e.payload as P;
                const cause = (p.cause ?? {}) as P;
                return (
                  <tr key={`${run}:${e.seq}`} data-testid={`change-${e.seq}`}>
                    <td className="station">{String(p.finding_id ?? "—")}</td>
                    <td>
                      {e.kind === "finding.stale" ? (
                        <>
                          <StatusChip status={String(p.freshness_from)} /> → <StatusChip status={String(p.freshness_to)} />
                        </>
                      ) : e.kind === "finding.recomputed" ? (
                        p.early_cutoff ? <StatusChip status="fresh" label="recomputed, unchanged" /> : <StatusChip status="running" label="recomputed, changed" />
                      ) : (
                        e.kind
                      )}
                    </td>
                    <td>{cause.kind ? <>{String(cause.kind)} <code>{String(cause.ref)}</code></> : "—"}</td>
                    <td className="mono">{Array.isArray(p.via) ? (p.via as string[]).join(" → ") : "—"}</td>
                    <td><Link href={traceHref(run, { step: e.seq })} className="mono">{run.slice(0, 10)}…#{e.seq}</Link></td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </main>
  );
}
