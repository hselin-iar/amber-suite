/**
 * Posture checklist (§P.9): one row per RT check from the `runtime_posture_check` findings, the
 * result replaced by a later `deployment.posture_checked` event. Icon + text + colour; a fact the
 * server marked stale is shown with its freshness time.
 */
import { StatusChip } from "@/components/StatusChip";
import { WordChip } from "./chips";
import { words, type PostureRow } from "./selectors";

const time = (t: string) => t.replace("T", " ").replace("Z", "");

export function PostureChecklist({ rows }: { rows: PostureRow[] }) {
  return (
    <section className="side-card dp-wide" data-testid="dp-posture" aria-label="Posture checklist">
      <h3>Posture checklist</h3>
      {rows.length === 0 ? (
        <p className="note">No runtime_posture_check result or posture event read.</p>
      ) : (
        <table className="ledger">
          <thead>
            <tr><th>check</th><th>result</th><th>severity</th><th>observed</th><th>fresh until</th></tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.check_id} data-testid={`dp-posture-${r.check_id}`}>
                <td className="mono">{r.check_id}</td>
                <td>
                  <WordChip word={r.result} />
                  {r.skipped_reason && <span className="note"> {words(r.skipped_reason)}</span>}
                  {r.liveSeq !== null && <span className="note mono"> live #{r.liveSeq}</span>}
                </td>
                <td>{r.severity ? <StatusChip status={r.severity} /> : <span className="note">not recorded</span>}</td>
                <td className="mono">
                  {Object.entries(r.observed).map(([k, v]) => <div key={k}>{k}={String(v)}</div>)}
                </td>
                <td>
                  {r.valueStatus === "stale" && <StatusChip status="stale" />}{" "}
                  {r.fresh_until ? <span className="mono">{time(r.fresh_until)}</span> : <span className="note">no window</span>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
