"use client";
/**
 * Hash-chain verify (§P.9): the button runs `deployment.audit_run` (through `onRun`, which the
 * route page wires to the tool route); the result is an envelope like any other. Shown as written:
 * the audit's PD-5 check row, `log_rows` / `log_hash_chain_ok` values, the first bad `seq` of an
 * `audit_log_gap`, and the run's `deployment.audit_completed` event when its events were read.
 */
import { ShieldQuestion } from "lucide-react";
import { useState } from "react";
import type { Envelope } from "@/contract";
import { WordChip } from "./chips";
import { shown, words, type ChainView } from "./selectors";

export function HashChainVerify({
  view,
  audit,
  onRun,
}: {
  view: ChainView;
  audit: Envelope | null;
  /** Runs deployment.audit_run for the run with this correlation id; absent when it cannot be called. */
  onRun?: (correlationId: string) => Promise<void>;
}) {
  const [corr, setCorr] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  return (
    <section className="side-card" data-testid="dp-chain" aria-label="Hash chain">
      <h3>Hash chain</h3>
      {onRun && (
        <form
          className="stack"
          onSubmit={(e) => {
            e.preventDefault();
            if (!corr) return;
            setBusy(true);
            setError(null);
            onRun(corr)
              .catch((err: unknown) => setError(err instanceof Error ? err.message : String(err)))
              .finally(() => setBusy(false));
          }}
        >
          <label className="field">
            Correlation id of the run
            <input className="input mono" value={corr} onChange={(e) => setCorr(e.target.value.trim())} placeholder="COR-…" />
          </label>
          <button type="submit" className="btn" disabled={!corr || busy} aria-busy={busy}>
            <ShieldQuestion size={15} aria-hidden="true" /> Verify hash chain
          </button>
          {error && <p className="note" role="alert">{error}</p>}
        </form>
      )}
      {!audit ? (
        <p className="note">No audit_run result read.</p>
      ) : (
        <>
          <p className="mono">result {audit.result_id}</p>
          <dl className="kv">
            <dt>chain check</dt>
            <dd>
              {view.chainCheck ? (
                <>
                  <WordChip word={view.chainCheck.result} /> {view.chainCheck.message} {view.chainCheck.location && <span className="mono note">({view.chainCheck.location})</span>}
                </>
              ) : (
                "not recorded"
              )}
            </dd>
          </dl>
          {(view.logRows !== null || view.chainOk !== null) && (
            <p data-testid="dp-chain-values" className="mono">
              log_rows {shown(view.logRows)} · log_hash_chain_ok {shown(view.chainOk)}
            </p>
          )}
          {view.gaps.map((g, i) => (
            <div key={i} className="notice" data-tone="bad" data-testid="dp-chain-gap">
              <WordChip word="fail" label={words(g.gap_kind)} />{" "}
              first bad seq {shown(g.first_bad_seq)} · rows checked {g.rows_checked} · log_hash_chain_ok {String(g.log_hash_chain_ok)}
              {g.step_ref && <span className="mono"> · {g.step_ref}</span>}
            </div>
          ))}
          {view.completed && (
            <p className="note mono" data-testid="dp-chain-completed">
              audit_completed: rows {shown(view.completed.rows)} · chain_ok {shown(view.completed.chain_ok)} · blocking {shown(view.completed.blocking_count)}
            </p>
          )}
        </>
      )}
    </section>
  );
}
