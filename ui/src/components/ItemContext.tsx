/**
 * Why an item reached a person: the findings it is about, each with its recorded confidence and a
 * link to the cited page, read from the stored envelopes. Display only.
 */
import { FileSearch } from "lucide-react";
import Link from "next/link";
import type { Envelope } from "@/contract";
import { evidenceHref, runHref } from "@/lib/links";
import { ConfidenceGauge } from "./Intel";
import { StatusChip } from "./StatusChip";

export function ItemContext({ runId, findingIds, envelopes, showRun = true }: {
  runId: string; findingIds: string[]; envelopes: Envelope[]; showRun?: boolean;
}) {
  const rows = findingIds.map((id) => {
    for (const env of envelopes) {
      const f = env.findings.find((x) => x.finding_id === id);
      if (f) return { id, env, f };
    }
    return { id, env: null, f: null };
  });
  return (
    <div className="ictx">
      {showRun && (
        <p className="note">
          From run <Link href={runHref(runId)} className="mono">{runId}</Link>
        </p>
      )}
      {rows.length === 0 && <p className="note">No finding is attached to this item.</p>}
      {rows.map(({ id, env, f }) =>
        f && env ? (
          <div key={id} className="ictx-row">
            <p className="ictx-statement">{f.statement}</p>
            <div className="ictx-meta">
              <ConfidenceGauge confidence={f.confidence} />
              <StatusChip status={f.severity} />
              {f.evidence_ids.slice(0, 2).map((evId) => {
                const ev = env.evidence.find((e) => e.evidence_id === evId);
                return ev ? (
                  <Link key={evId} href={evidenceHref(env.result_id, ev, f.finding_id)} className="src-link">
                    <FileSearch size={14} aria-hidden="true" />
                    {ev.document_id ?? "source"} · page {ev.locator?.page ?? "?"}
                  </Link>
                ) : null;
              })}
              <span className="mono note">{id.slice(0, 12)}…</span>
            </div>
          </div>
        ) : (
          <p key={id} className="note"><span className="mono">{id}</span> (its stored result is not readable from the API)</p>
        ),
      )}
    </div>
  );
}
