"use client";
/**
 * Eval scorecard. Reads `GET /v1/scorecard` when the API serves it (the demo server serves the
 * committed dev-split scorecard that `make eval` wrote); otherwise the file `reports/scorecard.json`
 * can be opened from disk and stays in this browser tab. The console formats the rows; it scores nothing.
 */
import { FileUp } from "lucide-react";
import { useState } from "react";
import { SitRep, type SitCell } from "@/components/Intel";
import { ErrorNotice, Loading } from "@/components/Notices";
import { Scorecard, type ScorecardRow } from "@/components/Scorecard";
import { RouteNotServed, useScorecard } from "@/lib/api";

export default function ScorecardPage() {
  const served = useScorecard();
  const [rows, setRows] = useState<ScorecardRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [name, setName] = useState<string | null>(null);
  const shown = rows ?? served.data?.rows ?? null;
  const source = rows ? `file ${name}` : served.data ? "served by the API" : null;
  const dangerous = shown?.reduce((n, r) => n + r.dangerous_errors, 0) ?? 0;
  const unsupported = shown?.reduce((n, r) => n + r.unsupported_claims, 0) ?? 0;
  const claims = shown?.reduce((n, r) => n + r.claims_total, 0) ?? 0;
  const cases = shown?.reduce((n, r) => n + r.n_cases, 0) ?? 0;
  const cells: SitCell[] = shown
    ? [
        { id: "dangerous", label: "Dangerous errors", value: dangerous, status: dangerous === 0 ? "pass" : "fail", statusLabel: dangerous === 0 ? "target 0 met" : "target 0 missed", sub: "A wrong answer a person would act on" },
        { id: "unsupported", label: "Unsupported claims", value: unsupported, unit: `of ${claims}`, status: unsupported === 0 ? "pass" : "fail", statusLabel: unsupported === 0 ? "target 0 met" : "target 0 missed", sub: "Claims no cited source supports" },
        { id: "cases", label: "Cases scored", value: cases, sub: `${shown.length} specialist row${shown.length === 1 ? "" : "s"}, synthetic cases only` },
      ]
    : [];
  return (
    <main className="page">
      <header className="page-head">
        <div>
          <h1>Scorecard</h1>
          <p className="sub">Eval results with Wilson intervals and the dangerous-error headlines, as <code>make eval</code> wrote them{source ? ` (${source})` : ""}.</p>
        </div>
        <div className="tools">
          <label className="btn">
            <FileUp size={15} aria-hidden="true" /> Open scorecard.json
            <input type="file" accept="application/json,.json" className="sr-only" aria-label="Open scorecard.json"
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (!f) return;
                setName(f.name);
                f.text().then((t) => {
                  const body = JSON.parse(t) as { rows?: ScorecardRow[] };
                  if (!Array.isArray(body.rows)) throw new Error("no rows[] in this file");
                  setRows(body.rows);
                  setError(null);
                }).catch((err: unknown) => setError(err instanceof Error ? err.message : String(err)));
              }} />
          </label>
        </div>
      </header>
      {error && <div className="notice" data-tone="bad" role="alert">Could not read {name}: {error}</div>}
      {served.error && !(served.error instanceof RouteNotServed) && <ErrorNotice error={served.error} />}
      {shown ? (
        <>
          <SitRep label="Scorecard headlines" cells={cells} />
          <Scorecard rows={shown} />
        </>
      ) : served.isLoading ? (
        <Loading label="Loading the scorecard" />
      ) : (
        <div className="start">
          <div>
            <h2>No scorecard loaded</h2>
            <p className="lede">
              This API serves no scorecard route yet. Run <code>make eval SPLIT=dev</code>, then open <code>reports/scorecard.json</code>:
              the headline counts (dangerous errors, unsupported claims, target 0) and the Wilson intervals appear here. The file stays in this browser tab.
            </p>
          </div>
        </div>
      )}
    </main>
  );
}
