"use client";
/**
 * The run's findings as one artifact in the reply (AI Elements Artifact + InlineCitation): a
 * card per category with a plain sentence, opening to a table of severity, finding and source. Each source chip previews the recorded quote on
 * hover and opens the cited page beside the conversation on click. Every field is read from the
 * stored finding and its evidence; nothing is summarised or re-judged here.
 */
import { FileSearch } from "lucide-react";
import { InlineCitation, InlineCitationCard, InlineCitationCardBody, InlineCitationQuote, InlineCitationSource } from "@/components/ai-elements/inline-citation";
import { HoverCardTrigger } from "@/components/ui/hover-card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import type { Evidence } from "@/contract";
import { distinctSources, explain, payloadSource } from "@/lib/findings";
import type { FindingRow, UnreadFinding } from "@/lib/run-data";
import { specialistLabel } from "@/lib/specialists";
import { FindingGroups } from "../FindingGroups";
import { StatusChip } from "../StatusChip";
import type { EvidenceTarget } from "./EvidencePane";

export type VerifierMap = Record<string, Record<string, string>>;

const CHIP = "inline-flex h-6 items-center gap-1 rounded-full border bg-secondary px-2 text-xs whitespace-nowrap text-secondary-foreground hover:bg-accent";

function sourceWords(ev: Evidence): string {
  if (ev.document_id) return `${ev.document_id}${ev.locator ? `, p. ${ev.locator.page}` : ""}`;
  if (ev.url) {
    try { return new URL(ev.url).hostname; } catch { return "web source"; }
  }
  return "calculation";
}

function SourceChip({ row, ev, onOpen }: { row: FindingRow; ev: Evidence; onOpen: (t: EvidenceTarget) => void }) {
  return (
    <InlineCitation>
      <InlineCitationCard>
        <HoverCardTrigger asChild>
          <button
            type="button"
            onClick={() => onOpen({ resultId: row.resultId, evidenceId: ev.evidence_id, findingId: row.finding.finding_id })}
            className={CHIP}
            aria-label={`Open the cited source ${sourceWords(ev)}`}
          >
            <FileSearch className="size-3" aria-hidden="true" />
            {sourceWords(ev)}
          </button>
        </HoverCardTrigger>
        <InlineCitationCardBody>
          <div className="flex flex-col gap-2 p-3">
            <InlineCitationSource title={sourceWords(ev)} description={ev.verified ? "Quote checked against the page" : "Quote not checked against the page"} />
            <InlineCitationQuote>{ev.quote.length > 280 ? `${ev.quote.slice(0, 277)}…` : ev.quote}</InlineCitationQuote>
          </div>
        </InlineCitationCardBody>
      </InlineCitationCard>
    </InlineCitation>
  );
}

export function FindingsArtifact({ rows, unread, stale, verifier, onOpenEvidence }: {
  rows: FindingRow[]; unread: UnreadFinding[]; stale: string[]; verifier: VerifierMap; onOpenEvidence: (t: EvidenceTarget) => void;
}) {
  const blocking = rows.filter((r) => r.finding.severity === "blocking").length;
  const review = rows.filter((r) => r.finding.severity === "review").length;
  return (
    <section className="findings-artifact flex flex-col gap-2" aria-label="Findings">
      <div>
        <h3 className="text-sm font-medium">Findings</h3>
        <p className="text-xs text-muted-foreground">
          {rows.length} finding{rows.length === 1 ? "" : "s"}
          {blocking > 0 ? ` · ${blocking} blocking` : ""}{review > 0 ? ` · ${review} to review` : ""}. Open a category, then click a source to see it on the page.
        </p>
      </div>
      <FindingGroups rows={rows}>
        {(list) => (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="w-28">Severity</TableHead>
                <TableHead>Finding</TableHead>
                <TableHead className="w-56">Source</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {list.map((r) => {
                const f = r.finding;
                const checks = Object.entries(verifier[f.finding_id] ?? {});
                const failed = checks.filter(([, v]) => v === "fail").length;
                const sources = distinctSources(r.evidence);
                const own = payloadSource(r);
                const why = explain(r);
                return (
                  <TableRow key={f.finding_id} data-testid={`finding-${f.finding_id}`} data-severity={f.severity} className="align-top">
                    <TableCell><StatusChip status={f.severity} /></TableCell>
                    <TableCell className="whitespace-normal">
                      <p className="text-sm leading-snug">{f.statement}</p>
                      {why && <p className="mt-1 text-sm leading-snug">{why}</p>}
                      <p className="mt-1 flex flex-wrap gap-x-2 text-xs text-muted-foreground">
                        <span>{specialistLabel(r.envelope.specialist.id)}</span>
                        <span title={`${f.confidence.kind}, ${f.confidence.calibration}, ${f.confidence.method}`}>{f.confidence.band} confidence{f.confidence.calibration === "uncalibrated" ? " (uncalibrated)" : ""}</span>
                        {stale.includes(f.finding_id) && <StatusChip status="stale" />}
                        {checks.length > 0 && <span>{failed > 0 ? `${failed} of ${checks.length} checks failed` : `${checks.length} checks passed or skipped`}</span>}
                        {f.dispute_state && f.dispute_state !== "none" && <span>dispute {f.dispute_state}</span>}
                      </p>
                    </TableCell>
                    <TableCell className="whitespace-normal">
                      {own ? (
                        <button type="button" onClick={() => onOpenEvidence(own)} className={CHIP} aria-label={`Open the cited source ${own.documentId}, p. ${own.page}`}>
                          <FileSearch className="size-3" aria-hidden="true" />
                          {own.documentId}, p. {own.page}
                        </button>
                      ) : sources.length === 0 ? (
                        <span className="text-xs text-muted-foreground">No source cited</span>
                      ) : (
                        <span className="flex flex-wrap gap-1">
                          {sources.map((ev) => <SourceChip key={ev.evidence_id} row={r} ev={ev} onOpen={onOpenEvidence} />)}
                        </span>
                      )}
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        )}
      </FindingGroups>
      {unread.map((u) => (
        <p key={`${u.resultId}#${u.findingId}`} data-testid={`finding-${u.findingId}`} className="text-xs text-muted-foreground">
          A finding was recorded, but its stored result could not be read from the API ({u.reason}).
        </p>
      ))}
    </section>
  );
}
