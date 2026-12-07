"use client";
/**
 * The run's findings as one artifact in the reply (AI Elements Artifact + InlineCitation): a
 * sortable table of severity, finding and source. Each source chip previews the recorded quote on
 * hover and opens the cited page beside the conversation on click. Every field is read from the
 * stored finding and its evidence; nothing is summarised or re-judged here.
 */
import { ArrowDownUp, FileSearch } from "lucide-react";
import { useMemo, useState } from "react";
import { Artifact, ArtifactContent, ArtifactDescription, ArtifactHeader, ArtifactTitle } from "@/components/ai-elements/artifact";
import { InlineCitation, InlineCitationCard, InlineCitationCardBody, InlineCitationQuote, InlineCitationSource } from "@/components/ai-elements/inline-citation";
import { HoverCardTrigger } from "@/components/ui/hover-card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import type { Evidence } from "@/contract";
import type { FindingRow, UnreadFinding } from "@/lib/run-data";
import { specialistLabel } from "@/lib/specialists";
import { StatusChip } from "../StatusChip";
import type { EvidenceTarget } from "./EvidencePane";

export type VerifierMap = Record<string, Record<string, string>>;

const RANK: Record<string, number> = { blocking: 0, review: 1, info: 2 };
type SortKey = "severity" | "finding" | "source";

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
            className="inline-flex h-6 items-center gap-1 rounded-full border bg-secondary px-2 text-xs whitespace-nowrap text-secondary-foreground hover:bg-accent"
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
  const [sort, setSort] = useState<{ key: SortKey; dir: 1 | -1 }>({ key: "severity", dir: 1 });
  const sorted = useMemo(() => {
    const val = (r: FindingRow): string | number =>
      sort.key === "severity" ? (RANK[r.finding.severity] ?? 9) : sort.key === "finding" ? r.finding.statement.toLowerCase() : (r.evidence[0] ? sourceWords(r.evidence[0]) : "~");
    return [...rows].sort((a, b) => {
      const x = val(a), y = val(b);
      return (x < y ? -1 : x > y ? 1 : 0) * sort.dir;
    });
  }, [rows, sort]);
  const blocking = rows.filter((r) => r.finding.severity === "blocking").length;
  const review = rows.filter((r) => r.finding.severity === "review").length;
  const head = (key: SortKey, label: string, className?: string) => (
    <TableHead className={className} aria-sort={sort.key === key ? (sort.dir === 1 ? "ascending" : "descending") : "none"}>
      <button type="button" className="inline-flex items-center gap-1 hover:text-foreground"
        onClick={() => setSort((s) => ({ key, dir: s.key === key ? (s.dir === 1 ? -1 : 1) : 1 }))}>
        {label} <ArrowDownUp className="size-3" aria-hidden="true" />
      </button>
    </TableHead>
  );
  return (
    <Artifact className="findings-artifact bg-card shadow-none">
      <ArtifactHeader className="bg-card">
        <div>
          <ArtifactTitle>Findings</ArtifactTitle>
          <ArtifactDescription className="text-xs">
            {rows.length} finding{rows.length === 1 ? "" : "s"}
            {blocking > 0 ? ` · ${blocking} blocking` : ""}{review > 0 ? ` · ${review} to review` : ""}. Click a source to see it on the page.
          </ArtifactDescription>
        </div>
      </ArtifactHeader>
      <ArtifactContent className="p-0">
        <Table>
          <TableHeader>
            <TableRow>
              {head("severity", "Severity", "w-28")}
              {head("finding", "Finding")}
              {head("source", "Source", "w-56")}
            </TableRow>
          </TableHeader>
          <TableBody>
            {sorted.map((r) => {
              const f = r.finding;
              const checks = Object.entries(verifier[f.finding_id] ?? {});
              const failed = checks.filter(([, v]) => v === "fail").length;
              return (
                <TableRow key={`${r.resultId}#${f.finding_id}`} data-testid={`finding-${f.finding_id}`} data-severity={f.severity} className="align-top">
                  <TableCell><StatusChip status={f.severity} /></TableCell>
                  <TableCell className="whitespace-normal">
                    <p className="text-sm leading-snug">{f.statement}</p>
                    <p className="mt-1 flex flex-wrap gap-x-2 text-xs text-muted-foreground">
                      <span>{specialistLabel(r.envelope.specialist.id)}</span>
                      <span title={`${f.confidence.kind}, ${f.confidence.calibration}, ${f.confidence.method}`}>{f.confidence.band} confidence{f.confidence.calibration === "uncalibrated" ? " (uncalibrated)" : ""}</span>
                      {stale.includes(f.finding_id) && <StatusChip status="stale" />}
                      {checks.length > 0 && <span>{failed > 0 ? `${failed} of ${checks.length} checks failed` : `${checks.length} checks passed or skipped`}</span>}
                      {f.dispute_state && f.dispute_state !== "none" && <span>dispute {f.dispute_state}</span>}
                    </p>
                  </TableCell>
                  <TableCell className="whitespace-normal">
                    {r.evidence.length === 0 ? (
                      <span className="text-xs text-muted-foreground">No source cited</span>
                    ) : (
                      <span className="flex flex-wrap gap-1">
                        {r.evidence.slice(0, 3).map((ev) => <SourceChip key={ev.evidence_id} row={r} ev={ev} onOpen={onOpenEvidence} />)}
                        {r.evidence.length > 3 && <span className="text-xs text-muted-foreground">+{r.evidence.length - 3}</span>}
                      </span>
                    )}
                  </TableCell>
                </TableRow>
              );
            })}
            {unread.map((u) => (
              <TableRow key={`${u.resultId}#${u.findingId}`} data-testid={`finding-${u.findingId}`}>
                <TableCell><StatusChip status="skipped" label="not readable" /></TableCell>
                <TableCell colSpan={2} className="text-xs whitespace-normal text-muted-foreground">
                  A finding was recorded, but its stored result could not be read from the API ({u.reason}).
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </ArtifactContent>
    </Artifact>
  );
}
