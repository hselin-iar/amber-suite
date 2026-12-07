/**
 * Eval scorecard (`reports/scorecard.json`, written by eval/scorecard.py): headlines first
 * (dangerous errors and unsupported claims, target 0), then outcomes with their Wilson and
 * case-clustered intervals exactly as computed by the harness. The view formats; it does not score.
 */
import { SpecialistMark } from "./Intel";
import { StatusChip } from "./StatusChip";

export interface RateCI {
  k: number;
  n: number;
  rate: number;
  ci_low: number;
  ci_high: number;
}

export interface ScorecardRow {
  specialist: string;
  split: string;
  ablation: string | null;
  mode: string;
  eval_run_id: string;
  n_cases: number;
  repeats: number;
  dangerous_errors: number;
  unsupported_claims: number;
  claims_total: number;
  pass_hat_k: RateCI;
  field_accuracy: RateCI;
  field_accuracy_cluster_ci: { point: number; lo: number; hi: number };
  omitted_fields: number;
  hallucinated_fields: number;
  abstained_runs: number;
  failed_runs: number;
  run_ms_p50: number;
  run_ms_p95: number;
}

const pct = (x: number) => `${Math.round(x * 100)}%`;

function Interval({ ci }: { ci: RateCI }) {
  return (
    <span className="ci">
      <span className="mono">{ci.k}/{ci.n} = {pct(ci.rate)}</span>{" "}
      <span className="note">[{pct(ci.ci_low)}, {pct(ci.ci_high)}]</span>
      <svg width="80" height="8" aria-hidden="true" className="ci-bar">
        <rect x="0" y="3" width="80" height="2" fill="var(--border)" />
        <rect x={ci.ci_low * 80} y="1" width={Math.max(1, (ci.ci_high - ci.ci_low) * 80)} height="6" fill="var(--muted)" stroke="var(--muted-foreground)" />
        <rect x={ci.rate * 80 - 1} y="0" width="2" height="8" fill="var(--foreground)" />
      </svg>
    </span>
  );
}

export function Scorecard({ rows, caseHref }: { rows: ScorecardRow[]; caseHref?: (row: ScorecardRow) => string | null }) {
  if (rows.length === 0) return <div className="empty">No eval rows in this scorecard.</div>;
  const key = (r: ScorecardRow) => `${r.specialist}|${r.split}|${r.ablation ?? ""}|${r.mode}`;
  return (
    <div className="stack">
      <section>
        <div className="section-head"><h2>Headlines</h2><span className="note">target 0 for both</span></div>
        <ul className="board">
          {rows.map((r) => (
            <li key={key(r)} className="board-row score-row" data-attention={r.dangerous_errors > 0}>
              <div className="board-main">
                <div className="board-head">
                  <SpecialistMark id={r.specialist} />
                  <span className="board-meta">{r.split} · {r.mode}{r.ablation ? ` · ablation ${r.ablation}` : ""} · {r.n_cases} cases × {r.repeats}</span>
                </div>
              </div>
              <div className="board-side score-side">
                <span className="rd" data-zero={r.dangerous_errors === 0}>
                  <span className="num">{r.dangerous_errors}</span>
                  <small>dangerous errors</small>
                  <StatusChip status={r.dangerous_errors === 0 ? "pass" : "fail"} label={r.dangerous_errors === 0 ? "target met" : "target missed"} />
                </span>
                <span className="rd">
                  <span className="num">{r.unsupported_claims} / {r.claims_total}</span>
                  <small>unsupported / claims</small>
                  <StatusChip status={r.unsupported_claims === 0 ? "pass" : "fail"} label={r.unsupported_claims === 0 ? "target met" : "target missed"} />
                </span>
              </div>
            </li>
          ))}
        </ul>
      </section>
      <section>
        <div className="section-head"><h2>Outcomes</h2><span className="note">Wilson 95%; field accuracy also case-clustered</span></div>
        <div className="ledger-scroll">
          <table className="ledger">
            <thead>
              <tr><th className="station">specialist</th><th>cases × repeats</th><th>pass^k</th><th>field accuracy</th>
                <th>cluster CI</th><th className="num">omitted / hallucinated</th><th className="num">abstained / failed</th><th className="num">run ms p50 / p95</th><th>eval run</th></tr>
            </thead>
            <tbody>
              {rows.map((r) => {
                const href = caseHref?.(r);
                return (
                  <tr key={key(r)}>
                    <td className="station"><SpecialistMark id={r.specialist} /></td>
                    <td className="num">{r.n_cases} × {r.repeats}</td>
                    <td><Interval ci={r.pass_hat_k} /></td>
                    <td><Interval ci={r.field_accuracy} /></td>
                    <td className="note">[{pct(r.field_accuracy_cluster_ci.lo)}, {pct(r.field_accuracy_cluster_ci.hi)}]</td>
                    <td className="num">{r.omitted_fields} / {r.hallucinated_fields}</td>
                    <td className="num">{r.abstained_runs} / {r.failed_runs}</td>
                    <td className="num">{r.run_ms_p50} / {r.run_ms_p95}</td>
                    <td className="mono">{href ? <a href={href}>{r.eval_run_id}</a> : r.eval_run_id}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
