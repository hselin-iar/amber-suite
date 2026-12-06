"use client";
/** Audit: every control, answer and decision recorded on the runs in view, searchable, exportable. */
import { Download } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useMemo, useState } from "react";
import { EgressPanel } from "@/components/EgressPanel";
import { SitRep, type SitCell } from "@/components/Intel";
import { Empty } from "@/components/Notices";
import { StatusChip } from "@/components/StatusChip";
import { describe } from "@/components/TraceTimeline";
import { useProfile } from "@/lib/api";
import { traceHref } from "@/lib/links";
import { useEventStore, useRunStreams } from "@/lib/sse";
import { EgressLogTable } from "@/panels/deployment/EgressLogTable";
import { decisionRows } from "@/panels/deployment/selectors";

const AUDITED = (kind: string) =>
  kind.startsWith("control.") || kind === "decision.recorded" || kind.startsWith("open_item.") || kind.startsWith("handoff.") || kind === "gate.fired";
const CONTROL_STREAM = "RUN-CONTROLS";

export default function AuditPage() {
  return (
    <Suspense fallback={null}>
      <Audit />
    </Suspense>
  );
}

function Audit() {
  const params = useSearchParams();
  const linkedRun = params.get("run");
  const linkedSeq = Number(params.get("seq"));
  const highlight = linkedRun && Number.isInteger(linkedSeq) && linkedSeq > 0 ? { run: linkedRun, seq: linkedSeq } : null;
  const recent = useEventStore((s) => s.recent);
  const ids = useMemo(() => [...new Set([...recent, ...(linkedRun ? [linkedRun] : []), CONTROL_STREAM])], [recent, linkedRun]);
  const streams = useRunStreams(ids);
  const profile = useProfile();
  const [query, setQuery] = useState("");
  const [withPayloads, setWithPayloads] = useState(false);
  const all = useMemo(
    () => ids.flatMap((id) => streams[id]?.events ?? []).sort((a, b) => a.ts.localeCompare(b.ts) || a.seq - b.seq),
    [ids, streams],
  );
  const rows = all.filter((e) => AUDITED(e.kind)).filter((e) => {
    if (!query) return true;
    const hay = `${e.run_id} ${e.kind} ${e.actor} ${describe(e)}`.toLowerCase();
    return hay.includes(query.toLowerCase());
  });
  const egress = all.filter((e) => e.kind === "egress.decision");

  const egressRows = decisionRows(egress);
  const denied = egressRows.filter((r) => r.decision !== "allow" && r.decision !== "ok_redacted").length;
  const kindCount = (pred: (k: string) => boolean) => all.filter((e) => pred(e.kind)).length;
  const cells: SitCell[] = [
    { id: "events", label: "Audited events", value: rows.length, unit: query ? "matching" : "recorded", sub: `${ids.length - 1} run${ids.length === 2 ? "" : "s"} in view` },
    { id: "controls", label: "Operator controls", value: kindCount((k) => k.startsWith("control.")), unit: "issued", sub: "each attributed to its actor" },
    { id: "decisions", label: "Decisions", value: kindCount((k) => k === "decision.recorded"), unit: "recorded", sub: "humans decide; agents never do" },
    { id: "gates", label: "Gates and handoffs", value: kindCount((k) => k === "gate.fired" || k.startsWith("handoff.")), unit: "events" },
    {
      id: "egress", label: "Egress rows", value: egressRows.length, unit: "on runs in view",
      status: denied > 0 ? "blocked" : egressRows.length > 0 ? "pass" : undefined,
      statusLabel: denied > 0 ? `${denied} blocked` : egressRows.length > 0 ? "none blocked" : undefined,
      sub: egressRows.length === 0 ? "none recorded on these runs" : undefined,
    },
  ];

  const exportBundle = () => {
    const bundle = rows.map((e) => ({
      event_id: e.event_id, run_id: e.run_id, seq: e.seq, ts: e.ts, kind: e.kind, actor: e.actor,
      payload_hash: e.payload_hash, ...(withPayloads ? { payload: e.payload } : {}),
    }));
    const blob = new Blob([JSON.stringify({ exported_from: "amber-console", events: bundle }, null, 2)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "amber-audit-bundle.json";
    a.click();
    URL.revokeObjectURL(a.href);
  };

  return (
    <main className="page">
      <header className="page-head">
        <div>
          <h1>Audit</h1>
          <p className="sub">Controls, answers, decisions, gates and handoffs, each an attributable event. Search by run, kind, actor or text.</p>
        </div>
        <div className="tools">
          <label className="sr-only" htmlFor="q">Search</label>
          <input id="q" className="input" placeholder="Search the ledger" value={query} onChange={(e) => setQuery(e.target.value)} />
          <label className="field" style={{ flexDirection: "row", display: "flex", gap: 6, alignItems: "center" }}>
            <input type="checkbox" checked={withPayloads} onChange={(e) => setWithPayloads(e.target.checked)} /> include payloads
          </label>
          <button type="button" className="btn" onClick={exportBundle} disabled={rows.length === 0}>
            <Download size={15} aria-hidden="true" /> Export bundle
          </button>
        </div>
      </header>
      <SitRep label="Audit situation" cells={cells} />
      <div className="split">
        {rows.length === 0 ? (
          <div className="sheet"><Empty title={query ? "Nothing matches." : "No audited events on the runs in view."} /></div>
        ) : (
          <div className="ledger-scroll">
            <table className="ledger">
              <thead>
                <tr><th className="station">Event</th><th>Kind</th><th>Actor</th><th>Recorded</th><th>Time</th></tr>
              </thead>
              <tbody>
                {rows.map((e) => (
                  <tr key={e.event_id} data-testid={`audit-${e.event_id}`}>
                    <td className="station"><Link href={traceHref(e.run_id, { step: e.seq })}>{e.run_id.slice(0, 12)}…#{e.seq}</Link></td>
                    <td>
                      {e.kind.startsWith("control.") ? <StatusChip status={e.kind.slice(8)} label={e.kind} /> : <code>{e.kind}</code>}
                    </td>
                    <td>{e.actor}</td>
                    <td>{describe(e)}</td>
                    <td className="mono note">{e.ts.replace("T", " ").replace("Z", "")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <aside className="stack">
          <EgressPanel profile={profile.data ?? null} decisions={egress} />
          <section className="side-card">
            <h3>Hash chain</h3>
            <p className="note">
              EgressLog chain verification runs <code>deployment.audit_run</code> from <Link href="/deployment">Egress &amp; profile</Link>; this ledger shows each event&apos;s payload hash and, below, each egress row&apos;s seq and row hash.
            </p>
          </section>
        </aside>
      </div>
      <section aria-labelledby="egress-log-h" className="stack">
        <h2 id="egress-log-h">EgressLog rows</h2>
        <p className="sub">One row per egress.decision event on the runs in view, each mirroring a hash-chained EgressLog row.</p>
        <EgressLogTable rows={decisionRows(egress)} highlight={highlight} />
      </section>
    </main>
  );
}
