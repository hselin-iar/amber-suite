"use client";
/** Eval scorecard from `reports/scorecard.json` (opened from disk: no route serves it yet). */
import { FileUp } from "lucide-react";
import { useState } from "react";
import { Scorecard, type ScorecardRow } from "@/components/Scorecard";

export default function ScorecardPage() {
  const [rows, setRows] = useState<ScorecardRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [name, setName] = useState<string | null>(null);
  return (
    <main className="page">
      <header className="page-head">
        <div>
          <h1>Scorecard</h1>
          <p className="sub">Eval results with Wilson intervals and the dangerous-error headlines, as <code>make eval</code> wrote them.</p>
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
      {rows ? (
        <Scorecard rows={rows} />
      ) : (
        <div className="notice">
          No route serves the scorecard yet. Open <code>reports/scorecard.json</code> from <code>make eval</code>; it stays in this browser tab.
        </div>
      )}
    </main>
  );
}
