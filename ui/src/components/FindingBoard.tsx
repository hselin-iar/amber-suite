"use client";
/**
 * The findings of a run as a board: statement, recorded confidence, severity, freshness, the
 * verifier's V1-V5 outcome and, under each, the sources it cites, one click from the page region.
 * Display only: every field is read from the stored finding, its evidence and the run's events.
 */
import { FileSearch } from "lucide-react";
import Link from "next/link";
import type { Evidence } from "@/contract";
import { documentPagePngUrl } from "@/lib/api";
import { distinctSources, explain, payloadSource, readableStatements } from "@/lib/findings";
import { evidenceLink, type FindingRow, type UnreadFinding } from "@/lib/run-data";
import { FindingGroups } from "./FindingGroups";
import { ConfidenceGauge, SpecialistMark } from "./Intel";
import { StatusChip } from "./StatusChip";

export type VerifierMap = Record<string, Record<string, string>>;

const TONE: Record<string, string> = { pass: "ok", fail: "bad", skip: "quiet", skipped: "quiet" };

function locatorWords(ev: Evidence): string {
  const l = ev.locator;
  const parts: string[] = [];
  if (ev.document_id) parts.push(ev.document_id);
  else if (ev.url) parts.push(ev.url);
  if (l) {
    parts.push(`page ${l.page}`);
    if (l.row !== null && l.row !== undefined) parts.push(`row ${l.row}`);
    if (l.col !== null && l.col !== undefined) parts.push(`col ${l.col}`);
  }
  return parts.join(" · ") || "no locator recorded";
}

function Source({ row, ev }: { row: FindingRow; ev: Evidence }) {
  const quote = ev.quote.length > 140 ? `${ev.quote.slice(0, 137)}…` : ev.quote;
  return (
    <li className="src">
      <Link href={evidenceLink(row, ev)} className="src-link" aria-label={`Open evidence ${ev.evidence_id}`}>
        <FileSearch size={14} aria-hidden="true" />
        <span>{locatorWords(ev)}</span>
      </Link>
      <q className="src-quote">{quote}</q>
      <span className="src-meta">
        <span className="mono">{ev.evidence_id.slice(0, 9)}…</span>
        <StatusChip status={ev.verified ? "pass" : "skipped"} label={ev.verified ? "quote verified" : "quote not verified"} />
      </span>
    </li>
  );
}

export function FindingBoard({ rows, unread, stale, verifier }: {
  rows: FindingRow[]; unread: UnreadFinding[]; stale: string[]; verifier: VerifierMap;
}) {
  const say = readableStatements(rows);
  const board = (list: FindingRow[]) => (
    <ul className="fboard">
      {list.map((r) => {
        const f = r.finding;
        const isStale = stale.includes(f.finding_id);
        const checks = Object.entries(verifier[f.finding_id] ?? {});
        const shown = distinctSources(r.evidence);
        const own = payloadSource(r);
        const why = explain(r);
        return (
          <li key={`${r.resultId}#${f.finding_id}`} className="fboard-row" data-testid={`finding-${f.finding_id}`} data-severity={f.severity}>
            <div className="fboard-main">
              <p className="fboard-statement">{say(f.statement)}</p>
              {why && <p>{why}</p>}
              <span className="fboard-from"><SpecialistMark id={r.envelope.specialist.id} /> <span className="mono">{r.resultId}</span></span>
              {(f.values ?? []).length > 0 && (
                <dl className="fboard-values">
                  {(f.values ?? []).map((v) => {
                    const ev = r.evidence.find((e) => e.evidence_id === v.evidence_ids?.[0]);
                    return (
                      <div key={v.field}>
                        <dt className="mono">{v.field}</dt>
                        <dd>{ev ? <Link href={evidenceLink(r, ev)}>{String(v.value)}{v.unit ? ` ${v.unit}` : ""}</Link> : <>{String(v.value)}{v.unit ? ` ${v.unit}` : ""}</>}</dd>
                        {v.status !== "ok" && <StatusChip status={v.status === "stale" ? "stale" : v.status === "conflicting" ? "blocking" : "skipped"} label={v.status} />}
                      </div>
                    );
                  })}
                </dl>
              )}
              {own ? (
                <p>
                  <a href={documentPagePngUrl(own.documentId, own.page)} className="src-link" target="_blank" rel="noreferrer">
                    <FileSearch size={14} aria-hidden="true" />
                    <span>{own.documentId} · page {own.page}</span>
                  </a>
                </p>
              ) : shown.length === 0 ? (
                <p className="note">No evidence is cited for this finding.</p>
              ) : (
                <ul className="src-list" aria-label={`Sources of ${f.finding_id}`}>
                  {shown.map((ev) => <Source key={ev.evidence_id} row={r} ev={ev} />)}
                </ul>
              )}
            </div>
            <div className="fboard-side">
              <span className="mono fboard-id" title={f.finding_id}>{f.finding_id.slice(0, 14)}…</span>
              <StatusChip status={f.severity} />
              <ConfidenceGauge confidence={f.confidence} />
              <StatusChip status={isStale ? "stale" : (f.freshness ?? "fresh")} />
              {checks.length > 0 && (
                <span className="fboard-checks" role="img" aria-label={`Verifier: ${checks.map(([k, v]) => `${k} ${v}`).join(", ")}`} title={checks.map(([k, v]) => `${k} ${v}`).join(" · ")}>
                  {checks.map(([k, v]) => <i key={k} data-tone={TONE[v] ?? "quiet"} />)}
                  <small>V1–V5</small>
                </span>
              )}
              {f.dispute_state && f.dispute_state !== "none" && <StatusChip status={f.dispute_state === "resolved" ? "answered" : "review"} label={`dispute ${f.dispute_state}`} />}
            </div>
          </li>
        );
      })}
    </ul>
  );
  return (
    <>
      <FindingGroups rows={rows}>{board}</FindingGroups>
      <ul className="plain">
      {unread.map((u) => (
        <li key={`${u.resultId}#${u.findingId}`} className="fboard-row" data-testid={`finding-${u.findingId}`}>
          <div className="fboard-main">
            <p className="note">
              <span className="mono">{u.findingId}</span> was emitted, but its stored result <code>{u.resultId}</code> is not readable from the API ({u.reason}).
            </p>
          </div>
        </li>
      ))}
      </ul>
    </>
  );
}
